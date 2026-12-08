"""Check every published chapter, both teaching phases, the map and the served audio."""
import argparse
from collections import Counter
from hashlib import file_digest, sha256
from html import escape
import json
from math import isfinite
from pathlib import Path
import re
from shutil import copyfileobj
from tempfile import TemporaryFile
from urllib.request import Request, urlopen
import wave

from lol_coach import classroom_narration, classroom_view, classroom_voice
from lol_coach.file_model_bridge import atomic_json, file_sha256
from scripts.audit_course_run import audit
from scripts.render_classroom_audio import teaching_excerpt


def require(condition, message):
    if not condition:
        raise ValueError(message)


def _caption_clock(seconds):
    milliseconds = round(seconds * 1000)
    seconds, millis = divmod(milliseconds, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f'{hours:02}:{minutes:02}:{seconds:02}.{millis:03}'


def _verify_media(stream, timeline, captions, edition):
    audio_sha = file_digest(stream, 'sha256').hexdigest()
    require(audio_sha == timeline['audio_sha256'], 'HTTP 整课 WAV 摘要与时间轴不符')
    stream.seek(0)
    expected_vtt = ['WEBVTT', '']
    checked_clips = 0
    with wave.open(stream, 'rb') as wav:
        rate, frames = wav.getframerate(), wav.getnframes()
        require((rate, frames) == (timeline['sample_rate'], timeline['frames'])
                and frames > 0 and rate > 0 and frames/rate == timeline['duration']
                and (wav.getnchannels(), wav.getsampwidth(), wav.getcomptype()) == (1, 2, 'NONE'),
                'HTTP 音频格式或时长与时间轴不符')
        for chapter in timeline['chapters']:
            cues = chapter['cues']
            require(cues and (chapter['start'], chapter['end']) == (cues[0]['start'], cues[-1]['end']),
                    f"第 {chapter['step']} 停章节边界与逐句字幕不符")
            for cue in cues:
                start, end = cue['start'], cue['end']
                require(all(isfinite(t) and 0 <= t <= frames/rate and round(t*rate)/rate == t for t in (start,end))
                        and start == wav.tell()/rate and end > start, '字幕时间未对齐连续音频采样')
                count = round(end*rate) - wav.tell()
                pcm = wav.readframes(count)
                require(len(pcm) == 2*count, 'HTTP 逐句音频被截断')
                if edition is not None or 'pcm_sha256' in cue:
                    require(cue.get('pcm_sha256') == sha256(pcm).hexdigest(), 'HTTP 逐句音频摘要与字幕不符')
                    checked_clips += 1
                expected_vtt.extend([f'{_caption_clock(start)} --> {_caption_clock(end)}', escape(cue['text']), ''])
        require(wav.tell() == frames, '字幕未覆盖整条音轨')
    require(captions.splitlines() == '\n'.join(expected_vtt).splitlines(), '实际 VTT 的文字或起止时间与时间轴不符')
    return audio_sha, checked_clips


def _matching_editions(chapter, lesson, review):
    decision = classroom_voice.lesson_text(lesson).strip()
    bodies = {'teaching_excerpt': '', 'complete_review': ''}
    if review['available']:
        bodies['teaching_excerpt'] = '回看一条关键记录。\n' + teaching_excerpt(review)
        bodies['complete_review'] = '看看后来发生了什么。\n' + classroom_voice.review_text(review)
    actual = [(cue['phase'], cue['text']) for cue in chapter['cues']]
    matches = set()
    for edition, retrospective in bodies.items():
        sections = [('decision', decision)]
        if retrospective:
            sections.append(('retrospective', retrospective))
        expected = [(phase, phrase) for phase, body in sections
                    for phrase in re.findall(r'[^。！？；\n]+[。！？；]*',body)]
        script = '\n'.join(body for _,body in sections)
        if expected == actual and sha256(script.encode()).hexdigest() == chapter['oral_sha256']:
            matches.add(edition)
    return matches


def verify_local_narration(session, root, engine):
    """Prove the complete track matches this lesson, without a replay or a browser."""
    summary = classroom_view.session_summary(session)
    fingerprint = file_sha256(session/'manifest.json')
    binding_path = root/'course-binding.json'
    binding_hash = file_sha256(binding_path)
    binding = json.loads(binding_path.read_bytes())
    require(binding.get('edition') == 'complete_review', '需要包含完整事后讲评的音轨')
    directory = classroom_narration.track(root, engine, summary, fingerprint, session)
    require(directory is not None, '音轨与指定课程、引擎或讲义版本不符')
    timeline = json.loads((directory/'timeline.json').read_bytes())
    edition = classroom_narration.edition_sha256(session)
    captions = (directory/'course.vtt').read_text(encoding='utf-8-sig')
    with (directory/'course.wav').open('rb') as stream:
        audio_hash, pcm_count = _verify_media(stream, timeline, captions, edition)
    chapters = timeline['chapters']
    phases = Counter()
    for chapter in chapters:
        step = chapter['step']
        lesson = classroom_view.step_detail(session, step)['lesson']
        review = classroom_view.step_review(session, step)
        require('complete_review' in _matching_editions(chapter, lesson, review),
                f'第 {step} 停语音与正式课堂文字不符')
        phases.update(cue['phase'] for cue in chapter['cues'])
    require(len(chapters) == summary['coverage']['total'] == summary['coverage']['available']
            and chapters and pcm_count == sum(phases.values()), '章节或逐句声音摘要不完整')
    require(file_sha256(binding_path) == binding_hash and file_sha256(session/'manifest.json') == fingerprint
            and classroom_narration.track(root, engine, summary, fingerprint, session) == directory,
            '核验期间课程或音轨发生变化')
    return dict(schema='course-narration-audit/v1', engine=engine, chapters=len(chapters),
                phase_cues=dict(phases), verified_pcm_cues=pcm_count, verified_vtt_cues=sum(phases.values()),
                seconds=timeline['duration'], audio_sha256=audio_hash, binding_sha256=binding_hash,
                manifest_sha256=fingerprint)


def verify(session, port):
    def get(route, **headers):
        with urlopen(Request(f'http://127.0.0.1:{port}'+route,headers=headers),timeout=45) as response:
            return response.status,response.read()
    def data(route):
        return json.loads(get(route)[1])
    course=audit(session)
    require(course['course_complete'],'课程缺少已封存章节')
    edition = classroom_narration.edition_sha256(session)
    view=data('/api/session')
    local = classroom_view.session_summary(session)
    require(all(view.get(k) == v for k,v in local.items() if k not in ('duration','duration_clock')),
            'HTTP 公开课表与本机课堂不一致')
    track=view.get('narration_url')
    require(track in ('/listen/system/', '/listen/neural/'), '缺少当前版本可播放的音轨')
    timeline=data(track+'timeline.json')
    require(timeline.get('edition_sha256') == edition and all(timeline[k]==view[k]
            for k in ('match_id','role','team','champion')), '音轨与本机课程版本或身份不符')
    chapters=timeline['chapters']
    require(view['map_clock'] and view['coverage']==dict(total=course['planned'],available=course['planned'])
            and len(chapters)==len(view['stops'])==course['planned'],'播放器与封存课时不一致')
    status,header=get(track+'course.wav',Range='bytes=0-11')
    require(status==206 and len(header)==12 and header[:4]==b'RIFF' and header[8:]==b'WAVE','音频分段响应不符')
    captions=get(track+'course.vtt')[1].decode('utf-8-sig')
    with urlopen(f'http://127.0.0.1:{port}{track}course.wav', timeout=45) as response, TemporaryFile() as raw:
        require(response.status == 200, '整轨请求未返回完整音频')
        copyfileobj(response,raw)
        raw.seek(0)
        audio_sha, checked_clips = _verify_media(raw, timeline, captions, edition)
    cues=[c for chapter in chapters for c in chapter['cues']]
    manifest=json.loads((session/'manifest.json').read_bytes())
    phases=Counter()
    observed=0
    editions={'teaching_excerpt','complete_review'}
    for stop,chapter,original in zip(view['stops'],chapters,manifest['steps'],strict=True):
        path='/api/steps/'+str(stop['step'])
        decision,review=data(path),data(path+'/review')
        local_decision=classroom_view.step_detail(session,stop['step'])
        require({k:v for k,v in decision.items() if k!='map'} ==
                {k:v for k,v in local_decision.items() if k!='map'},f"第 {stop['step']} 停 HTTP 事前讲解与本机显示内容不符")
        require(review==classroom_view.step_review(session,stop['step']),f"第 {stop['step']} 停 HTTP 事后讲评与本机显示内容不符")
        editions &= _matching_editions(chapter, decision['lesson'], review)
        require(editions,f"第 {stop['step']} 停配音逐句与课堂实际讲解不符")
        require(decision['at']==stop['at']==chapter['at']==original['at_seconds'] and stop['step']==chapter['step']
                and decision['team']==view['team'] and bool(decision['lesson']['first_step']),'讲解与游戏时刻不符')
        kinds={c['phase'] for c in chapter['cues']}
        require('decision' in kinds and kinds<={'decision','retrospective'},'缺事前讲解')
        require(('retrospective' in kinds)==review['available'],'回看与字幕范围不符')
        if review['available']:
            require(all(review[k] for k in ('observed','tradeoff','lesson')),'回看缺少实际经过或教学')
            observed+=1
        phases.update(kinds)
    require(observed==course['retrospective']['with_evidence'],'有证据的回看数量不一致')
    a,b=(data('/api/map-at?t='+str(t)) for t in (1,272))
    require(a['at']==1 and b['at']==272 and {k:v for k,v in a.items() if k!='at'}!={k:v for k,v in b.items() if k!='at'},
            '两个游戏时刻的小地图未变化')
    require(edition == classroom_narration.edition_sha256(session), '验收期间课堂勘误发生变化')
    return dict(team=view['team'],role=view['role'],stops=len(chapters),windows=course['retrospective']['sealed'],
                observed_windows=observed,phase_chapters=dict(phases),cue_count=len(cues),seconds=timeline['duration'],
                audio_sha256=audio_sha,engine=timeline['engine']['name'],range_status=206,
                edition_sha256=edition,verified_http_decisions=len(chapters),verified_http_reviews=len(chapters),
                verified_vtt_cues=len(cues),verified_pcm_cues=checked_clips,audio_frames=timeline['frames'],
                map_seconds=[1,272],dialogue_provider=view['dialogue_provider'])


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('session',type=Path)
    parser.add_argument('--port',type=int,required=True)
    parser.add_argument('--output',type=Path)
    args=parser.parse_args()
    result=verify(args.session,args.port)
    if args.output:
        atomic_json(args.output,result)
    print(json.dumps(result,ensure_ascii=False))
