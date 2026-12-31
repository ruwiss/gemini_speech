import base64
import functools
import json
import os
import queue
import select
import socket
import ssl
import threading
import urllib.parse

from . import messages
from .audio_processing import SpeechInput

HOST = "generativelanguage.googleapis.com"
PATH = (
    "/ws/google.ai.generativelanguage.v1beta.GenerativeService."
    "BidiGenerateContent"
)
RATE = 16000
WIDTH = 2
CHUNK = 3200  # 100 ms, 1600 frames
MAX_PCM = 10 * 60 * RATE * WIDTH
MIN_PCM = RATE * WIDTH // 5
MIME = "audio/pcm;rate=16000"
SMART_FINAL_TIMEOUT = 12.0
DEFAULT_DICTATION_MODEL = "gemini-3.5-transcribe-live"
DICTATION_MODELS = {
    DEFAULT_DICTATION_MODEL: "Gemini 3.5 Transcribe Live",
    "gemini-transcribe-live-1": "Gemini Transcribe Live 1",
}


class LiveSession:
    def __init__(self, api_key, language="", mode="SMART", *, dictation_language="",
                 enhance_audio=True, dictation_model=DEFAULT_DICTATION_MODEL):
        self._key = (api_key or "").strip()
        self._language = (language or "").strip()
        self._mode = "VERBATIM" if str(mode).strip().upper() == "VERBATIM" else "SMART"
        self._dictation_language = dictation_language
        self._dictation_model = dictation_model
        self._enhance_audio = enhance_audio
        self._lock = threading.Lock()
        self._queue = queue.Queue()
        self._thread = None
        self._sock = None
        self._buf = bytearray()
        self._finals = []
        self._smart_text = None
        self._smart_final_at = None
        self._interim = ""
        self._sent = 0
        self._queued_bytes = 0
        self._closing = False
        self.text = ""
        self.used_preview = False
        self.error = ""
        self._opened = 0.0
        self._end_seen = False
        self._completed = False
        self._translated = ""
        self._heard_in = 0.0
        self._heard_out = 0.0
        self.limit_hit = threading.Event()
        self.done = threading.Event()

    def fresh(self):
        if self.done.is_set() or self.error:
            return False
        if self._opened and _now() - self._opened > 8 * 60:
            return False
        return True

    def open(self):
        if not self._key:
            raise RuntimeError(messages.API_KEY_MISSING)
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def push(self, pcm):
        if pcm and not self.done.is_set():
            self._queued_bytes += len(pcm)
            self._queue.put(pcm)

    def finish(self):
        self._queue.put(None)
        if self._thread is not None:
            remaining = max(0, self._queued_bytes - self._sent) / (RATE * WIDTH)
            self._thread.join(timeout=25 + remaining)
            if self._thread.is_alive():
                self.cancel()
                self.error = messages.REQUEST_FAILED
                self.text = self.preview()
        if self.text.strip():
            return self.text.strip()
        if self.error:
            raise RuntimeError(self.error)
        raise RuntimeError(messages.NO_SPEECH)

    def preview(self):
        return self._text()

    def cancel(self, *, wait=True):
        self._closing = True
        self._queue.put(None)
        self._close()
        if wait and self._thread is not None:
            self._thread.join(timeout=2)

    def _run(self):
        try:
            self._sock = _connect(self._key)
            if self._closing:
                return
            self._send(self._setup_message())
            setup = self._next_message(15)
            if setup is None or "setupComplete" not in setup:
                raise RuntimeError(_failure(setup, self._key))
            self._opened = _now()
            pending = bytearray()
            speech_input = SpeechInput(RATE) if self._enhance_audio else None
            next_send = 0.0
            ending = False
            while not self._closing:
                self._drain(0)
                if self.error:
                    break
                item = self._take(0.02)
                if item:
                    pending.extend(item)
                if item is None or self._end_seen:
                    ending = True
                while pending and (ending or len(pending) >= CHUNK):
                    # The Live API rejects a buffered recording sent in a burst.
                    # Read server events while pacing both replay and live audio.
                    while not self._closing and not self.error and (delay := next_send - _now()) > 0:
                        self._drain(min(0.05, delay))
                    if self.error or self._closing:
                        break
                    if self._sent >= MAX_PCM:
                        self.limit_hit.set()
                        pending.clear()
                        ending = True
                        break
                    size = min(len(pending), CHUNK)
                    if self._sent + size > MAX_PCM:
                        size = MAX_PCM - self._sent
                    pcm = bytes(pending[:size])
                    next_send = max(next_send, _now() - 0.1) + size / (RATE * WIDTH)
                    self._send_audio(speech_input.process(pcm) if speech_input else pcm)
                    del pending[:size]
                if self.error or self._closing:
                    break
                if not ending:
                    continue
                if self._sent < MIN_PCM:
                    raise RuntimeError(messages.RECORDING_TOO_SHORT)
                if self._language:
                    self._collect_translation()
                    break
                self._send_audio(b"\x00" * (RATE * WIDTH * 12 // 100))
                self._send({"realtimeInput": {"audioStreamEnd": True}})
                self._collect_final()
                break
            if not self._language and self._mode == "SMART":
                self.used_preview = bool(self._interim.strip())
            self.text = self._text()
            if not self.text and not self.error and not self._closing:
                if self.limit_hit.is_set():
                    self.error = messages.RECORDING_TOO_LONG
                else:
                    self.error = messages.NO_SPEECH
        except Exception as exc:
            if not self._closing:
                detail = _redact(str(exc), self._key)
                if "CERTIFICATE_VERIFY_FAILED" in detail or "certificate verify failed" in detail.lower():
                    self.error = messages.SSL_FAILED
                else:
                    self.error = detail[:80] or messages.REQUEST_FAILED
        finally:
            if self.error and not self._closing:
                # Keep the available text even when the WebSocket closes mid-turn.
                self.text = self._text()
            self._close()
            self.done.set()

    def _send_audio(self, pcm):
        self._sent += len(pcm)
        self._send({
            "realtimeInput": {
                "audio": {
                    "data": base64.b64encode(pcm).decode("ascii"),
                    "mimeType": MIME,
                },
            },
        })

    def _take(self, timeout):
        try:
            item = self._queue.get(timeout=timeout)
        except queue.Empty:
            return False
        if item is None:
            self._end_seen = True
            return None
        blob = bytearray(item)
        while len(blob) < CHUNK:
            try:
                extra = self._queue.get_nowait()
            except queue.Empty:
                break
            if extra is None:
                self._end_seen = True
                break
            blob.extend(extra)
        return bytes(blob)

    def _text(self):
        with self._lock:
            if self._language:
                return " ".join(self._translated.split())
            if self._mode == "SMART" and self._smart_text is not None:
                return _smart_preview(self._smart_text, self._interim.strip())
            parts = [piece.strip() for piece in self._finals if piece and piece.strip()]
            interim = self._interim.strip()
            if interim:
                parts.append(interim)
            return " ".join(parts)

    def _collect_final(self):
        if self._mode == "SMART":
            self._collect_smart_final()
            return
        # The server answers audioStreamEnd with generationComplete, usually
        # 0.3-0.7s later. A pause before stopping can finish the turn early,
        # so fall back to the text settling.
        self._drain(0)
        self._completed = False
        started = _now()
        last = self._text()
        changed = started
        while _now() - started < 1.5 and not self._closing:
            self._drain(0.04)
            if self._completed:
                tail = _now() + 0.12
                while _now() < tail and not self._closing:
                    self._drain(0.04)
                return
            text = self._text()
            if text != last:
                last = text
                changed = _now()
            if _now() - started >= 0.9 and _now() - changed >= 0.3:
                return

    def _collect_smart_final(self):
        # A Smart final rewrites the whole document. A long turn can take
        # seconds to format even when the interim has stopped changing.
        started = _now()
        self._smart_final_at = None
        self._completed = False
        while not self._closing and not self.error:
            self._drain(0.04)
            now = _now()
            if now - started >= SMART_FINAL_TIMEOUT:
                return
            if self._interim.strip():
                continue
            if self._smart_final_at is not None:
                # Some sessions send only inputTranscription, without a
                # completion event. Allow a short window for another turn.
                if now - self._smart_final_at >= (0.12 if self._completed else 0.5):
                    return
            elif now - started >= 1.5:
                # The speaker may already have paused and finalized before stop.
                return

    def _collect_translation(self):
        # The translate model leaves the last words untranslated until more
        # audio streams past them in real time. audioStreamEnd does not flush
        # it and no completion arrives, so pace silence until the text settles.
        silence = b"\x00" * CHUNK
        started = _now()
        next_send = started
        while not self._closing and not self.error:
            now = _now()
            if now - started >= 6.0:
                return
            if now >= next_send:
                if self._sent + CHUNK > MAX_PCM:
                    return
                self._send_audio(silence)
                next_send += CHUNK / float(RATE * WIDTH)
            self._drain(max(0.0, min(0.05, next_send - _now())))
            now = _now()
            if not self._heard_in:
                # A short phrase can take about 2s to get its first transcript.
                if now - started >= 4.0:
                    return
                continue
            quiet = now - max(self._heard_in, self._heard_out)
            caught_up = self._heard_out >= self._heard_in
            if now - started >= 1.2 and caught_up and quiet >= 1.0:
                return

    def _drain(self, timeout):
        got = False
        while True:
            message = self._next_message(0 if got else timeout)
            if message is None:
                return got
            got = True
            self._apply(message)

    def _apply(self, message):
        if "error" in message:
            self.error = _failure(message, self._key)
            return
        content = message.get("serverContent") or {}
        if content.get("generationComplete") or content.get("turnComplete"):
            self._completed = True
        if self._language:
            # Translated text arrives as pieces, each with its own leading space.
            if (content.get("inputTranscription") or {}).get("text"):
                self._heard_in = _now()
            piece = (content.get("outputTranscription") or {}).get("text")
            if piece:
                with self._lock:
                    self._translated += piece
                self._heard_out = _now()
            return
        interim = content.get("interimInputTranscription") or {}
        final = content.get("inputTranscription") or {}
        with self._lock:
            if interim.get("text"):
                self._interim = interim["text"]
            if self._mode == "SMART":
                # Each Smart final replaces the entire transcript, including edits.
                if "inputTranscription" in content:
                    self._smart_text = (final.get("text") or "").strip()
                    self._smart_final_at = _now()
                    self._interim = ""
                return
            if final.get("text"):
                text = final["text"].strip()
                if self._finals and text.startswith(self._finals[-1].strip()):
                    self._finals[-1] = text
                elif text:
                    self._finals.append(text)
                # The final can stop short of the interim it replaces. Keep the rest.
                self._interim = _remainder(self._interim, text)

    def _setup_message(self):
        if self._language:
            return {
                "setup": {
                    "model": "models/gemini-3.5-live-translate-preview",
                    "generationConfig": {
                        "responseModalities": ["AUDIO"],
                        "translationConfig": {
                            "targetLanguageCode": self._language,
                            "echoTargetLanguage": True,
                        },
                    },
                    "inputAudioTranscription": {},
                    "outputAudioTranscription": {},
                },
            }
        transcription = {"mode": self._mode}
        if self._dictation_language:
            transcription["languageCodes"] = [self._dictation_language]
        # Never send the dictionary as customVocabulary. On unclear audio the model
        # writes those terms as if they were spoken. dictionary.apply corrects them locally.
        return {
            "setup": {
                "model": "models/" + self._dictation_model,
                "generationConfig": {"responseModalities": ["TEXT"]},
                "inputAudioTranscription": transcription,
            },
        }

    def _send(self, payload):
        _send_frame(self._sock, 1, json.dumps(payload).encode("utf-8"))

    def _next_message(self, timeout):
        payload = _read_message(self._sock, self._buf, timeout)
        if payload is None:
            return None
        if not payload:
            return {}
        return json.loads(payload.decode("utf-8"))

    def _close(self):
        sock = self._sock
        self._sock = None
        if sock is None:
            return
        raw = getattr(sock, "sock", None)
        if raw is not None:
            try:
                raw.shutdown(socket.SHUT_RDWR)
            except Exception:
                pass
        try:
            _send_frame(sock, 8, b"")
        except Exception:
            pass
        try:
            sock.close()
        except Exception:
            pass


@functools.lru_cache(maxsize=1)
def _ssl_context():
    cafile = os.environ.get("SSL_CERT_FILE") or ""
    if cafile and os.path.isfile(cafile):
        return ssl.create_default_context(cafile=cafile)
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _connect(key):
    raw = socket.create_connection((HOST, 443), timeout=20)
    sock = _ssl_context().wrap_socket(raw, server_hostname=HOST)
    nonce = base64.b64encode(os.urandom(16)).decode("ascii")
    query = urllib.parse.urlencode({"key": key})
    request = (
        "GET %s?%s HTTP/1.1\r\n"
        "Host: %s\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        "Sec-WebSocket-Key: %s\r\n"
        "Sec-WebSocket-Version: 13\r\n"
        "\r\n"
    ) % (PATH, query, HOST, nonce)
    sock.sendall(request.encode("ascii"))
    status, leftover = _read_headers(sock)
    if b" 101 " not in status:
        detail = status.decode("utf-8", errors="replace").split("\r\n", 1)[0]
        raise RuntimeError(_redact(detail, key) or messages.REQUEST_FAILED)
    sock.settimeout(None)
    holder = _Socket(sock, leftover)
    return holder


class _Socket:
    def __init__(self, sock, leftover):
        self.sock = sock
        self.pending_bytes = bytearray(leftover)

    def close(self):
        self.sock.close()


def _read_headers(sock):
    data = bytearray()
    while b"\r\n\r\n" not in data:
        chunk = sock.recv(4096)
        if not chunk:
            break
        data.extend(chunk)
        if len(data) > 65536:
            break
    head, _, rest = bytes(data).partition(b"\r\n\r\n")
    return head, rest


def _send_frame(holder, opcode, payload):
    mask = os.urandom(4)
    header = bytearray([0x80 | opcode])
    length = len(payload)
    if length < 126:
        header.append(0x80 | length)
    elif length < 65536:
        header.append(0x80 | 126)
        header.extend(length.to_bytes(2, "big"))
    else:
        header.append(0x80 | 127)
        header.extend(length.to_bytes(8, "big"))
    header.extend(mask)
    masked = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
    holder.sock.sendall(header + masked)


def _read_message(holder, carry, timeout):
    pieces = []
    opcode = None
    while True:
        frame = _read_frame(holder, carry, timeout if not pieces else 5)
        if frame is None:
            return None
        fin, kind, payload = frame
        if kind == 9:
            _send_frame(holder, 10, payload)
            continue
        if kind == 8:
            reason = payload[2:].decode("utf-8", errors="replace") if len(payload) > 2 else ""
            raise RuntimeError(reason or messages.REQUEST_FAILED)
        if kind in (1, 2):
            opcode = kind
            pieces.append(payload)
        elif kind == 0 and pieces:
            pieces.append(payload)
        if fin and pieces:
            return b"".join(pieces)
        if opcode is None and fin:
            return b""


def _read_frame(holder, carry, timeout):
    if not _wait(holder, carry, timeout):
        return None
    head = _exact(holder, carry, 2)
    first, second = head[0], head[1]
    length = second & 0x7F
    if length == 126:
        length = int.from_bytes(_exact(holder, carry, 2), "big")
    elif length == 127:
        length = int.from_bytes(_exact(holder, carry, 8), "big")
    mask = _exact(holder, carry, 4) if second & 0x80 else b""
    payload = _exact(holder, carry, length)
    if mask:
        payload = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
    return bool(first & 0x80), first & 0x0F, payload


def _wait(holder, carry, timeout):
    if len(carry) or holder.pending_bytes or holder.sock.pending():
        return True
    readable, _, _ = select.select([holder.sock], [], [], timeout)
    return bool(readable)


def _exact(holder, carry, size):
    while len(carry) < size:
        if holder.pending_bytes:
            carry.extend(holder.pending_bytes)
            holder.pending_bytes.clear()
            continue
        chunk = holder.sock.recv(max(4096, size - len(carry)))
        if not chunk:
            raise RuntimeError(messages.REQUEST_FAILED)
        carry.extend(chunk)
    out = bytes(carry[:size])
    del carry[:size]
    return out


def _failure(message, key):
    if not message:
        return messages.REQUEST_FAILED
    error = message.get("error") or {}
    text = error.get("message") or error.get("status") or messages.REQUEST_FAILED
    return _redact(str(text), key)[:80]


def _smart_preview(document, pending):
    # Live 1 can repeat the last few words of the previous turn in its
    # preview. Only trim an exact multi-word overlap, never a Smart final.
    if not document or not pending:
        return document or pending
    tail = document.rsplit(maxsplit=12)
    head = pending.split(maxsplit=12)
    for count in range(min(12, len(tail), len(head)), 1, -1):
        if tail[-count:] == head[:count]:
            pending = " ".join(head[count:])
            break
    return (document + " " + pending).rstrip()


def _remainder(interim, final):
    words = interim.split()
    done = final.split()
    if len(words) <= len(done):
        return ""
    plain = lambda word: "".join(ch for ch in word.lower() if ch.isalnum())
    if [plain(w) for w in words[:len(done)]] != [plain(w) for w in done]:
        return ""
    return " ".join(words[len(done):])


def _redact(text, key):
    if key:
        text = text.replace(key, "")
    return " ".join(text.split())


def _now():
    return __import__("time").monotonic()
