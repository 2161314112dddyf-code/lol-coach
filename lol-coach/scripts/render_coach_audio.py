"""Read a published coach edition aloud with the local voice, one WAV per stop plus a whole-course track.

Run it on the machine that has the local IndexTTS install (the same one scripts.render_classroom_audio uses):

    python -X utf8 -m scripts.render_coach_audio <course session> [--coach-edition DIR] [--engine neural|system]

The audio lands in <coach edition>/audio-<engine>/. The classroom then plays these files for the 教练版 tab
instead of rendering the system voice on demand, as long as the chapter text has not changed.
"""
import argparse
from hashlib import sha256
from html import escape
import io
import json
from pathlib import Path
import re
import shutil
import tempfile
import wave

from lol_coach import classroom_voice, coach_edition
from lol_coach.file_model_bridge import ROOT
from scripts import run_local_voice as voice
from scripts.render_classroom_audio import _stamp, local_synth, reusable_clips

AUDIO_INDEX = 'audio.json'
PAUSE_SECONDS = 0.35
STOP_PAUSE_SECONDS = 1.2


def stop_script(chapter):
    """Exactly what the classroom reads for the 教练版 tab of this stop."""
    return classroom_voice.spoken_coaching(coach_edition.spoken(chapter))


def script_sha(text):
    return sha256(text.encode('utf-8')).hexdigest()


def phrases(text):
    return [p.strip() for p in re.findall(r'[^。！？；\n]+[。！？；]*', text) if p.strip()]


def recorded_stop(coach_dir, engine, step, script):
    """The pre-rendered WAV for this stop, only if it was read from exactly this text."""
    folder = Path(coach_dir) / f'audio-{engine}'
    try:
        index = json.loads((folder / AUDIO_INDEX).read_text(encoding='utf-8'))
        row = index['stops'][str(step)]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    path = folder / row['file']
    if row.get('script_sha256') != script_sha(script) or path.parent != folder or not path.is_file():
        return None
    data = path.read_bytes()
    return data if sha256(data).hexdigest() == row.get('audio_sha256') else None


def build(session, coach_dir, engine='neural', reference=None, clip_cache=None, steps=None):
    session, coach_dir = Path(session).resolve(), Path(coach_dir).resolve()
    edition = coach_edition.published(coach_dir, session)
    chapters = edition['chapters']
    chosen = sorted(chapters) if not steps else [s for s in sorted(chapters) if s in set(steps)]
    if not chosen:
        raise ValueError('没有可朗读的教练版停点。')
    destination = coach_dir / f'audio-{engine}'
    reference = Path(reference or voice.LOCAL / 'reference-official.wav').resolve()
    rate, frames, vtt, stops = None, 0, ['WEBVTT', ''], {}
    with tempfile.TemporaryDirectory(dir=coach_dir) as temp:
        work = Path(temp)
        staged = work / 'audio'
        staged.mkdir()
        with (local_synth(engine, reference, work) as (render, provenance),
              reusable_clips(render, Path(clip_cache).resolve() if clip_cache else None, provenance) as synth,
              wave.open(str(staged / 'coach-edition.wav'), 'wb') as whole):
            for step in chosen:
                chapter = chapters[step]
                script = stop_script(chapter)
                minutes, _, seconds = chapter['clock'].partition(':')
                intro = f"第{step}停，{int(minutes)}分{int(seconds or 0)}秒。{chapter['title']}。"
                pcm = []
                for phrase in phrases(intro) + phrases(script):
                    with wave.open(io.BytesIO(synth(phrase)), 'rb') as clip:
                        if rate is None:
                            rate = clip.getframerate()
                            whole.setparams((1, 2, rate, 0, 'NONE', 'not compressed'))
                        if (clip.getnchannels(), clip.getsampwidth(), clip.getframerate()) != (1, 2, rate):
                            raise ValueError('语音采样格式发生变化。')
                        raw = clip.readframes(clip.getnframes())
                    if not raw:
                        raise ValueError(f'第{step}停有一句语音为空。')
                    pcm.append((phrase, raw + b'\0\0' * int(rate * PAUSE_SECONDS)))
                body = b''.join(raw for _, raw in pcm)
                name = f'{step:02}.wav'
                with wave.open(str(staged / name), 'wb') as single:
                    single.setparams((1, 2, rate, 0, 'NONE', 'not compressed'))
                    single.writeframes(body)
                for phrase, raw in pcm:
                    begin = frames / rate
                    frames += len(raw) // 2
                    vtt += [f'{_stamp(begin)} --> {_stamp(frames / rate)}', escape(phrase), '']
                    whole.writeframes(raw)
                gap = b'\0\0' * int(rate * STOP_PAUSE_SECONDS)
                whole.writeframes(gap)
                frames += len(gap) // 2
                stops[str(step)] = {'file': name, 'clock': chapter['clock'], 'script_sha256': script_sha(script),
                                    'audio_sha256': sha256((staged / name).read_bytes()).hexdigest()}
                print(f'第{step}停 已朗读（{len(pcm)} 句）', flush=True)
        (staged / 'coach-edition.vtt').write_text('\n'.join(vtt), encoding='utf-8')
        index = {'schema': 'coach-edition-audio/v1', 'engine': {k: v for k, v in provenance.items()
                                                                if k != 'network_attempts'},
                 'sample_rate': rate, 'duration': frames / rate, 'stops': stops}
        (staged / AUDIO_INDEX).write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding='utf-8')
        if coach_edition.published(coach_dir, session)['chapters'] != chapters:
            raise ValueError('朗读期间教练版讲稿发生变化，请重新生成。')
        if destination.exists():
            shutil.rmtree(destination)
        staged.rename(destination)
    return destination, index


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('session', type=Path, help='教练版对应的已封存课程目录')
    parser.add_argument('--coach-edition', type=Path, help='教练版目录（默认：data/private 下与课程匹配的最新一份）')
    parser.add_argument('--engine', choices=('neural', 'system'), default='neural')
    parser.add_argument('--reference-audio', type=Path, help='参考音色（默认：本机语音目录的 reference-official.wav）')
    parser.add_argument('--clip-cache', type=Path, help='可选：语句缓存，中断后重跑可复用已合成的句子')
    parser.add_argument('--steps', type=int, nargs='*', help='只朗读这些停点（会替换已有的配音目录）')
    args = parser.parse_args()
    folder = args.coach_edition or coach_edition.find_published(ROOT / 'data/private', args.session)
    if folder is None:
        parser.exit(2, '找不到与这份课程匹配的教练版。先运行 scripts.build_coach_edition。\n')
    if args.engine == 'system' and args.clip_cache:
        parser.exit(2, '语句缓存只用于本机神经语音。\n')
    try:
        target, index = build(args.session, folder, args.engine, args.reference_audio, args.clip_cache, args.steps)
    except (OSError, ValueError, KeyError, wave.Error, classroom_voice.VoiceUnavailable) as exc:
        parser.exit(2, f'教练版配音未完成：{exc}\n')
    print(f"{target}\n共 {len(index['stops'])} 停，{index['duration'] / 60:.1f} 分钟")


if __name__ == '__main__':
    main()
