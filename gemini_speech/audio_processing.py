from array import array
import math
import sys

_MAX_GAIN = 4.0  # +12 dB
_TARGET_RMS = 2600.0  # About -22 dBFS
_PEAK_LIMIT = 29490.0  # About -1 dBFS


class SpeechInput:
    """Condition mono Int16 PCM without changing its duration."""

    def __init__(self, rate):
        self._frame_samples = rate // 100
        self._high_pass = math.exp(-2 * math.pi * 65 / rate)
        self._previous_input = 0
        self._previous_output = 0.0
        self._noise_rms = 48.0
        self._speech_rms = 0.0
        self._gain = 1.0

    def process(self, pcm):
        samples = array("h", pcm)
        if sys.byteorder != "little":
            samples.byteswap()
        for start in range(0, len(samples), self._frame_samples):
            end = min(start + self._frame_samples, len(samples))
            filtered = []
            previous_input = self._previous_input
            previous_output = self._previous_output
            for index in range(start, end):
                sample = samples[index]
                previous_output = self._high_pass * (previous_output + sample - previous_input)
                previous_input = sample
                filtered.append(previous_output)
            self._previous_input = previous_input
            self._previous_output = previous_output

            rms = math.sqrt(sum(sample * sample for sample in filtered) / len(filtered))
            peak = max(abs(sample) for sample in filtered)
            # Follow quiet sections quickly and let the noise estimate rise slowly
            # so syllables do not immediately raise the floor.
            tracked_noise = 0.8 * self._noise_rms + 0.2 * rms
            self._noise_rms = max(32.0, min(384.0, self._noise_rms * 1.006, tracked_noise))
            self._speech_rms = max(rms, self._speech_rms * 0.9)
            strength = min(1.0, max(0.0, self._speech_rms / self._noise_rms - 2.0))
            desired = min(_MAX_GAIN, max(1.0, _TARGET_RMS / max(1.0, self._speech_rms)))
            target = 1.0 + strength * (desired - 1.0)
            peak_gain = _PEAK_LIMIT / max(1.0, peak)
            gain = min(self._gain, peak_gain)
            smoothing = 0.2 if target > gain else 0.12
            end_gain = min(peak_gain, gain + smoothing * (target - gain))
            step = (end_gain - gain) / len(filtered)
            for index, sample in enumerate(filtered, start):
                gain += step
                samples[index] = round(sample * gain)
            self._gain = end_gain

        if sys.byteorder != "little":
            samples.byteswap()
        return samples.tobytes()
