"""Build a local, time-aligned audio course from a verified personal session."""
import argparse
from contextlib import contextmanager, ExitStack
from hashlib import sha256
from html import escape
import io
import inspect
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import wave

from lol_coach import classroom_narration, classroom_view, classroom_voice
from lol_coach.file_model_bridge import file_sha256
from lol_coach.dialogue_session import load_checkpoint
from lol_coach.reasoning_frame import digest
from scripts import run_local_voice as voice


def _stamp(t):
    ms = round(1000 * t)
    return f'{ms//3600000:02}:{ms//60000%60:02}:{ms//1000%60:02}.{ms%1000:03}'


@contextmanager
def local_synth(engine, reference, work):
    if engine == 'system':
        yield classroom_voice.render_text, {'name': 'Windows System.Speech'}
        return
    model = voice.LOCAL / 'models/index-tts-2.5'
    vendor = voice.LOCAL / 'vendor/index-tts'
    assets = voice.expected_assets(voice.LOCAL/'model-files.json', voice.LOCAL/'auxiliary-manifest.json')
    _, errors = voice.check_assets(model, assets, False)
    if errors:
        raise ValueError(str(errors))
    ref_sha = file_sha256(reference)
    with ExitStack() as stack:
        for key in ('HF_HUB_OFFLINE','TRANSFORMERS_OFFLINE','MODELSCOPE_OFFLINE','HF_HUB_DISABLE_TELEMETRY'):
            old = os.environ.get(key)
            if old is None:
                stack.callback(os.environ.pop, key, None)
            else:
                stack.callback(os.environ.__setitem__, key, old)
            os.environ[key] = '1'
        stack.callback(os.chdir, Path.cwd())
        os.chdir(vendor)
        sys.path.insert(0, str(vendor))
        stack.callback(sys.path.remove, str(vendor))
        attempts = stack.enter_context(voice.block_network())
        import torch
        from indextts.infer_v2_5 import IndexTTS2
        if not torch.cuda.is_available():
            raise ValueError('本机神经语音引擎需要 CUDA。')
        torch.manual_seed(123)
        tts = IndexTTS2(cfg_path=str(model/'config.yaml'), model_dir=str(model), device='cuda:0',
                        use_bf16=True, use_cuda_kernel=False, use_deepspeed=False, use_accel=False,
                        use_torch_compile=False, use_qwen_emo=False)
        def render(text):
            path = work/'cue.wav'
            tts.infer(spk_audio_prompt=str(reference), text=text, output_path=str(path), lang='ZH',
                      use_emo_text=False, use_random=False, duration_factor=1.0, verbose=False)
            audio = path.read_bytes()
            path.unlink()
            return audio
        yield render, dict(name='IndexTTS-2.5', reference_sha256=ref_sha, network_attempts=attempts)


def teaching_excerpt(review):
    if not review['available']:
        return ''
    observed = review.get('observed') or ''
    records = re.split(r'(?<=。)\s+(?=暂停后 )',observed)
    if len(records)>1:
        # Read one whole recorded event. The full chronological list stays in the evidence panel.
        event = next((row for row in records if '击杀' in row or '信号' in row or '对手（' in row),records[-1])
    else:
        event = observed
    notes = [event, review.get('tradeoff'), review.get('lesson')]
    if review.get('unknowns'):
        notes.append(review['unknowns'][0])
    return classroom_voice.spoken_coaching('\n'.join(dict.fromkeys(s.strip() for s in notes if s and s.strip())))


@contextmanager
def reusable_clips(render, cache, speaker):
    if cache is None:
        yield render
        return
    cache.parent.mkdir(parents=True,exist_ok=True)
    assets = [voice.LOCAL/'model-files.json',voice.LOCAL/'auxiliary-manifest.json',voice.LOCAL/'models/index-tts-2.5/config.yaml',
              voice.LOCAL/'vendor/index-tts/indextts/infer_v2_5.py']
    # Existing entries used the entire 2026-12-02 renderer as the source key.
    # Reuse it only for its byte-identical synthesis function. Changes to
    # reading the lesson or binding editions do not alter a given phrase's WAV.
    source = sha256(inspect.getsource(local_synth).encode('utf-8')).hexdigest()
    if source == '3e2c60f11547d19b53edf1c8a690b1b4cea1d56b997e6f9bfc5c168a6553e3e7':
        source = '641246704c36c5fe5040f6264fb8513af4e8741178c79c79873b742f0f83a01e'
    profile = digest(dict(source=source,settings={k:v for k,v in speaker.items() if k not in ('network_attempts','clip_cache')},
                          assets=[file_sha256(p) for p in assets]))
    speaker['clip_cache'] = {'reused':0,'synthesized':0}
    db = sqlite3.connect(cache,timeout=15)
    try:
        db.execute('CREATE TABLE IF NOT EXISTS clips(id TEXT PRIMARY KEY, hash TEXT NOT NULL, wav BLOB NOT NULL)')
        def synth(text):
            key = digest([profile,text])
            row = db.execute('SELECT hash,wav FROM clips WHERE id=?',(key,)).fetchone()
            if row:
                if sha256(row[1]).hexdigest()!=row[0]:
                    raise ValueError('已缓存音频的摘要发生变化。')
                speaker['clip_cache']['reused'] += 1
                return row[1]
            wav = render(text)
            speaker['clip_cache']['synthesized'] += 1
            with db:
                db.execute('INSERT OR IGNORE INTO clips VALUES(?,?,?)',(key,sha256(wav).hexdigest(),wav))
            return wav
        yield synth
    finally:
        db.close()


def build(session, destination, engine, reference, *, with_review=False, teaching_mix=False, clip_cache=None):
    with_review = with_review or teaching_mix
    if clip_cache is not None:
        if engine!='neural':
            raise ValueError('语句缓存需使用带模型和参考音色摘要的本机神经语音。')
        clip_cache=Path(clip_cache).resolve()
    session, destination, reference = session.resolve(), destination.resolve(), reference.resolve()
    if destination.exists():
        raise ValueError('音轨输出目录已存在，请另选新目录。')
    manifest = session/'manifest.json'
    fingerprint = file_sha256(manifest)
    edition = classroom_narration.edition_sha256(session)
    summary = classroom_view.session_summary(session)
    if not summary['stops'] or summary['coverage']['available'] != summary['coverage']['total']:
        raise ValueError('还有未封存的停点，整局音轨暂不可生成。')
    if with_review and not (session/'execution-review.md').is_file():
        raise ValueError('生成前后对照音轨前请先完成事后回看。')
    sources = classroom_narration.review_sources(session, summary['stops']) if with_review else None
    destination.parent.mkdir(parents=True, exist_ok=True)
    chapters, answer_hashes, vtt = [], [], ['WEBVTT', '']
    frames, rate = 0, None
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
        work = Path(temp)
        out = work/'course'/engine
        out.mkdir(parents=True)
        with (local_synth(engine, reference, work) as (render,provenance),
              reusable_clips(render,clip_cache,provenance) as synth, wave.open(str(out/'course.wav'), 'wb') as track):
            for stop in summary['stops']:
                idx = stop['step']
                _, answer = load_checkpoint(session, idx)
                lesson = classroom_view.step_detail(session, idx)['lesson']
                text = classroom_voice.lesson_text(lesson).strip()
                if not text:
                    raise ValueError(f'停点 {idx} 缺少讲解。')
                sections = {'decision':text}
                if with_review:
                    review = classroom_view.step_review(session,idx)
                    review_text = teaching_excerpt(review) if teaching_mix else classroom_voice.review_text(review)
                    if review_text:
                        intro = '回看一条关键记录。' if teaching_mix else '看看后来发生了什么。'
                        sections['retrospective'] = intro+'\n'+review_text
                answer_hashes.append(digest(answer))
                cues = []
                phrases = ((phase, phrase) for phase, body in sections.items()
                           for phrase in re.findall(r'[^。！？；\n]+[。！？；]*',body))
                for phase,phrase in phrases:
                    with wave.open(io.BytesIO(synth(phrase)), 'rb') as clip:
                        if rate is None:
                            rate = clip.getframerate()
                            track.setparams((1, 2, rate, 0, 'NONE', 'not compressed'))
                        if (clip.getnchannels(), clip.getsampwidth(), clip.getframerate()) != (1, 2, rate):
                            raise ValueError('语音采样格式发生变化。')
                        count = clip.getnframes()
                        raw = clip.readframes(count)
                        if not count or len(raw) != count * 2:
                            raise ValueError('语音分段为空或被截断。')
                        track.writeframes(raw)
                    begin, end = frames / rate, (frames + count) / rate
                    frames += count
                    cues.append(dict(text=phrase, start=begin, end=end, phase=phase,
                                     pcm_sha256=sha256(raw).hexdigest()))
                    vtt += [f'{_stamp(begin)} --> {_stamp(end)}', escape(phrase), '']
                text = '\n'.join(sections.values())
                chapters.append(dict(step=idx, at=stop['at'], oral_sha256=sha256(text.encode()).hexdigest(),
                                     start=cues[0]['start'], end=cues[-1]['end'], cues=cues))
                print(f'{idx}/{len(summary["stops"])}', flush=True)
        if file_sha256(manifest) != fingerprint or any(
                digest(load_checkpoint(session, c['step'])[1]) != h for c,h in zip(chapters,answer_hashes)):
            raise ValueError('生成期间封存讲解发生变化。')
        if with_review and sources!=classroom_narration.review_sources(session,summary['stops']):
            raise ValueError('生成音频期间实际经过发生变化。')
        (out/'course.vtt').write_text('\n'.join(vtt), encoding='utf8')
        info = {k:summary[k] for k in ('match_id','role','team','champion')}
        info.update(engine=provenance, sample_rate=rate, frames=frames, duration=frames/rate,
                    audio_sha256=file_sha256(out/'course.wav'), chapters=chapters)
        if edition is not None:
            info['edition_sha256'] = edition
        (out/'timeline.json').write_text(json.dumps(info, ensure_ascii=False), encoding='utf8')
        binding = dict(manifest_sha256=fingerprint, answer_sha256=answer_hashes,
                       oral_sha256=[c['oral_sha256'] for c in chapters],
                       timeline_sha256=file_sha256(out/'timeline.json'), captions_sha256=file_sha256(out/'course.vtt'))
        if edition is not None:
            binding['edition_sha256'] = edition
        if with_review:
            binding['review_sources'] = sources
            binding['edition'] = 'teaching_excerpt' if teaching_mix else 'complete_review'
        (out.parent/'course-binding.json').write_text(json.dumps(binding), encoding='utf8')
        if classroom_narration.edition_sha256(session) != edition:
            raise ValueError('生成音频期间课堂勘误版本发生变化。')
        out.parent.rename(destination)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('session', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--engine', choices=['neural','system'], default='neural')
    parser.add_argument('--reference-audio', type=Path, default=voice.LOCAL/'reference-official.wav')
    parser.add_argument('--with-review', action='store_true', help='每个停点先讲当时判断，再讲实际经过。')
    parser.add_argument('--teaching-mix',action='store_true',help='讲当时判断，再选一条经过，保留完整取舍和下次打法。')
    parser.add_argument('--clip-cache',type=Path,help='Reuse locally synthesized sentences after interruption')
    args = parser.parse_args()
    build(args.session,args.output,args.engine,args.reference_audio,with_review=args.with_review,
          teaching_mix=args.teaching_mix,clip_cache=args.clip_cache)
