"""Render a sealed lesson's current text using an installed Chinese system voice."""
from functools import lru_cache
import io
import os
import subprocess
import threading
import wave


class VoiceUnavailable(RuntimeError):
    pass


_LOCK = threading.Lock()
_SPEAK = """
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [Text.UTF8Encoding]::new($false)
$text = [Console]::In.ReadToEnd()
Add-Type -AssemblyName System.Speech
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
$wav = New-Object IO.MemoryStream
try {
    $voices = $synth.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Culture.Name -like 'zh*' }
    $selected = $voices | Sort-Object { $_.VoiceInfo.Culture.Name -ne 'zh-CN' } | Select-Object -First 1
    if (-not $selected) { exit 3 }
    $synth.SelectVoice($selected.VoiceInfo.Name)
    $synth.SetOutputToWaveStream($wav)
    $synth.Speak($text)
    $synth.SetOutputToNull()
    $bytes = $wav.ToArray()
    [Console]::OpenStandardOutput().Write($bytes,0,$bytes.Length)
} finally {
    $synth.Dispose()
    $wav.Dispose()
}
"""


@lru_cache(maxsize=4)
def _render(text):
    if os.name != 'nt':
        raise VoiceUnavailable('此机器没有可用的 Windows 离线中文朗读引擎。')
    try:
        result = subprocess.run(
            ['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', _SPEAK],
            input=text.encode('utf-8'), capture_output=True, timeout=40,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise VoiceUnavailable('本机中文语音引擎未能完成朗读。') from exc
    if result.returncode == 3:
        raise VoiceUnavailable('本机尚未安装离线中文系统音色。')
    if result.returncode != 0:
        raise VoiceUnavailable('本机中文语音引擎未能生成音频。')
    try:
        with wave.open(io.BytesIO(result.stdout)) as wav:
            if wav.getnframes() < 1:
                raise wave.Error('empty audio')
    except (wave.Error, EOFError) as exc:
        raise VoiceUnavailable('语音引擎未返回有效的 WAV 音频。') from exc
    return result.stdout


def render_text(text):
    with _LOCK:
        return _render(text)


def spoken_coaching(text):
    import re
    from .relative_positions import localize_champions
    from .resource_forecast import player_forecast_text
    from .review_pings import PING_TYPES
    labels = {**PING_TYPES,'own_sent':'本人发出','change_action':'换个动作','continue_action':'继续当前动作'}
    text = player_forecast_text(text)
    text = re.sub(r'(?<![A-Za-z0-9_])(?:[AF]\d+|0x[0-9a-fA-F]+)(?![A-Za-z0-9_])', '', text)
    text = re.sub(r'[a-z]+(?:_[a-z]+)+', lambda m:labels.get(m[0],m[0]), text)
    return re.sub(r'[ \t]+', ' ', localize_champions(text)).strip()


def lesson_text(lesson):
    lines = [lesson.get('first_step'), lesson.get('why'), *lesson.get('switch_if', [])]
    return spoken_coaching('\n'.join(dict.fromkeys(line.strip() for line in lines if line and line.strip())))


def review_text(review):
    if not review['available']:
        return ''
    parts = [review.get('observed'), review.get('tradeoff'), review.get('lesson'), *review.get('unknowns', [])]
    return spoken_coaching('\n'.join(line.strip() for line in parts if line and line.strip()))
