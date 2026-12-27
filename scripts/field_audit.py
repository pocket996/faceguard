"""Compare formal decisions with source-level labels and prepare pending review notes."""
import argparse
from collections import Counter, defaultdict
import csv
import json

from PIL import Image, ImageOps

from run_field_detection import OUT, result_for, samples, save_json
from field_location import audit_boxes
from import_field_cases import note_id
from faceguard.cases import LABELS, case_code
from faceguard.detection import detail_records, task_state
from faceguard.recheck import recheck


def write_table(name, rows):
    fields = list(dict.fromkeys(k for row in rows for k in row))
    with (OUT / name).open('w', newline='', encoding='utf-8-sig') as stream:
        writer = csv.DictWriter(stream, fields)
        writer.writeheader()
        writer.writerows(rows)


def triage(row, task, issue, stage, reason, **fields):
    opinion = LABELS['issue'][issue]
    scene = '实测1227 · ' + stage + ' · ' + row['scene']
    if len(reason) > 500 or len(scene) > 120:
        raise ValueError(row['sample_id'])
    return dict(task=task, opinion=opinion, status='pending', title=stage+' · '+opinion, reason=reason,
                case=dict(issue=issue, source=row['source'], group=row['group'], scene=scene,
                          stage='open', pool='regression', allowEval=False, allowTrain=False), **fields)


def classify(label, state):
    if state == 'unavailable':
        return 'unavailable'
    if label not in ('real','fake') or state not in ('attention','clear'):
        raise ValueError((label, state))
    if label == 'fake':
        return 'TP' if state == 'attention' else 'FN'
    return 'FP' if state == 'attention' else 'TN'


def fields_for(row):
    return dict(sample_id=row['sample_id'], group=row['group'], source=row['source'],
                scene=row['scene'], label=row['label'], condition=row.get('condition','original'),
                generator=row.get('generator') or row.get('metadata',{}).get('generator','') or (
                    'Realistic Vision V5.1' if row['source']=='luca_stimuli' else ''),
                path=row['path'], origin=row['origin'], sha256=row['sha256'])


def missing(row, result, box, remark):
    with Image.open(row['path']) as image:
        w,h = ImageOps.exif_transpose(image).size
    x,y,bw,bh = box
    rect = dict(x=max(0,x)/w, y=max(0,y)/h, w=(min(w,x+bw)-max(0,x))/w, h=(min(h,y+bh)-max(0,y))/h)
    proof = recheck(row['path'], result, rect=rect)
    return triage(row, 'location', 'missed_face', '定位', remark+' '+proof['summary'],
                  kind='manual', frame=-1, detail=-1, rect=rect, location_check=proof)


def photo(row, result, base=None, fixed=None):
    details = detail_records(result)
    scores, observations, notes = [], [], []
    # The second face is visually apparent on this one photo without official boxes.
    if row['sample_id'] == 'cf_0180cf3eab0f5bad' and result['faces']==1:
        notes.append(missing(row, result, [280,134,105,135],
                             '目视补标，右侧人物低头、手遮侧脸，原图只框出左侧。无官方框，不计入定位统计。'))
    for task in (['generation','manipulation'] if row['label']=='real' else ['generation']):
        candidates = [(i,d) for i,d in enumerate(details) if d['task']==task]
        decision = classify(row['label'], task_state(result,task))
        original = classify(row['label'],task_state(base,task)) if base else ''
        flags = [d['face_id'] for _,d in candidates if d['attention']]
        idx, peak = max(candidates, key=lambda x:x[1]['score'], default=(-1, {}))
        metrics = dict(fields_for(row), task=task, outcome=decision, original=original,
                       faces=len(candidates), alerts=len(flags), score=peak.get('score'),
                       threshold=peak.get('threshold'), peak_short_side=peak.get('quality',{}).get('metrics',{}).get('short_side_px'))
        for i,face in candidates:
            scores.append(dict(fields_for(row), task=task, face_id=face['face_id'], detail=i, score=face['score'],
                               threshold=face['threshold'], alert=face['attention'], **face['quality']['metrics']))
        for minimum in (32,48,64,96):
            remaining = [f for _,f in candidates if f['quality']['metrics']['short_side_px']>=minimum]
            # Withholding all faces means unavailable. Never count those as negatives.
            state = ('attention' if any(f['attention'] for f in remaining) else 'clear') if remaining else 'unavailable'
            metrics[f'if_min_{minimum}'] = classify(row['label'],state)
        observations.append(metrics)
        if not candidates and base and task=='generation':
            notes.append(missing(row,result,row['reference_box'],
                                 '受控变体原图可定位，处理后未定位。选区按原检测框映射，仅供核查。'))
        if decision not in ('FP','FN') or (base and decision == original):
            continue
        truth = '实拍对照，未标有生成或换脸' if row['label']=='real' else '整图生成，未提供换脸标签'
        scope = '文件级核对，逐脸真值未知。' if len(candidates)>1 else ''
        quality = peak['quality'].get('summary','')
        prefix = f"同源对照（{row['scene']}），原图{LABELS['task'][task]}判断正确。" if base else ''
        reason = (f"{prefix}{row['source']} {metrics['generator']} 标注为{truth}。"
                  f"定位 {len(candidates)} 张，最高分人脸 #{peak['face_id']}，"
                  f"短边 {metrics['peak_short_side']:.1f} 像素，模型分 {peak['score']:.4f}，阈值 {peak['threshold']:.4f}。"
                  f"越阈人脸 {flags or '无'}。{scope}{quality}")
        stage = '同源变化' if base else ('小脸判分' if metrics['peak_short_side']<48 else '模型判分')
        issue = 'false_positive' if decision=='FP' else 'false_negative'
        if row.get('condition')=='cover':
            # A mask changes the face content itself. Neither negative nor positive
            # forgery labels can be transferred automatically to the edited area.
            issue = 'request'
            reason += '灰块是人工覆盖，只检查受遮挡后的结论变化，不作为真假误判证据。'
        if fixed:
            reason += f"固定原裁剪范围再测，分数 {float(fixed[task]['fixed']):.4f}。"
        notes.append(triage(row, task, issue, stage, reason, detail=idx))
    return observations, scores, notes


def phase_means(frames):
    """Eight fixed offsets within sixteen equal time bins. No label-based selection."""
    means = []
    for phase in range(8):
        positions = [int((i+(phase+.5)/8) * len(frames)/16) for i in range(16)]
        scores = [frames[k]['scores'][0] for k in positions if frames[k]['scores']]
        if scores:
            means.append(sum(scores)/len(scores))
    return means


def dense_evidence(row, result):
    path = OUT / 'dense' / (row['sample_id'] + '.json')
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding='utf-8'))
    if (data['sha256']!=row['sha256'] or data['model_sha256']!=result['model_sha256']
            or len(data['frames'])!=row['frames']):
        raise ValueError(path)
    gaps = []
    for obs in result['observations']:
        ref = data['frames'][obs['frame_index']]
        for left, right in zip(ref['scores'], obs['faces'], strict=True):
            if data['threshold'] != right['threshold'] or (left>=data['threshold'])!=(right['score']>=right['threshold']):
                raise ValueError('Threshold mismatch')
            gaps.append(abs(left-right['score']))
    if max(gaps,default=0)>1e-5:
        raise ValueError('Decoder or score mismatch '+row['sample_id'])
    sampled = {x['frame_index'] for x in result['observations']}
    peak = [(max(f['scores']),f['frame']) for f in data['frames'] if f['scores']]
    positive = [i for score,i in peak if score>=data['threshold']]
    primary = [f['scores'][0] for f in data['frames'] if f['scores']]
    offsets = phase_means(data['frames'])
    threshold = result['legacy_baseline']['threshold']
    return dict(dense_frames=len(data['frames']), dense_with_faces=len(peak), dense_alert_frames=len(positive),
                dense_mean=sum(primary)/len(primary) if primary else None,
                phase_min=min(offsets,default=None), phase_max=max(offsets,default=None),
                phase_positive=sum(v>=threshold for v in offsets), phase_available=len(offsets),
                dense_unsampled_alert_frames=sum(i not in sampled for i in positive),
                dense_peak=max(peak,default=(None,None))[0], dense_peak_frame=max(peak,default=(None,None))[1],
                dense_max_difference=max(gaps,default=0), dense_checks=len(gaps))


def repeated_alert(observations, fps):
    """A diagnostic review cue on scheduled frames only, never on score-driven refinement."""
    previous = {}
    for obs in observations:
        if obs['phase'] != 'coverage':
            continue
        current = {}
        for face in obs['faces']:
            track = face.get('track_id')
            if track is None or face['decision']!='suspected_manipulation':
                continue
            indices = (previous.get(track, []) + [obs['frame_index']])[-3:]
            if len(indices)==3 and indices[-1]-indices[0]<=1.5*fps:
                return True
            current[track] = indices
        previous = current
    return False


def video(row, result):
    from faceguard.inference.video_analysis import coarse_targets
    _, legacy = coarse_targets(row['frames'], result['fps'])
    baseline, temporal = result['legacy_baseline'], result['temporal_review']
    decision = classify(row['label'],task_state(result,'manipulation'))
    detected = [(i,d) for i,d in enumerate(detail_records(result))]
    idx, peak = max(detected,key=lambda x:x[1]['score'],default=(-1,{}))
    hits = {d['frame_index'] for _,d in detected if d['attention']}
    full = dense_evidence(row,result)
    observations = result['observations']
    legacy_hits = [o for o in observations if o['frame_index'] in legacy and o['faces']]
    reference = [o['faces'][0]['score'] for o in legacy_hits]
    main_hits = sum(o['faces'][0]['decision']=='suspected_manipulation' for o in legacy_hits)
    if reference and abs(sum(reference)/len(reference)-baseline['score'])>1e-6:
        raise ValueError('Baseline formula changed')
    alert = baseline['decision']=='suspected_manipulation'
    local = temporal['decision']=='review_alerts'
    baseline_state = 'unavailable' if baseline['decision']=='no_face' else ('attention' if alert else 'clear')
    coverage = [o['faces'][0]['score'] for o in observations if o['phase']=='coverage' and o['faces']]
    stats = dict(fields_for(row), task='manipulation', outcome=decision, stratum=row['stratum'],
                 coarse_mean=sum(coverage)/len(coverage) if coverage else None,
                 baseline_outcome=classify(row['label'],baseline_state), local_alert=local,
                 consecutive_review=repeated_alert(observations,result['fps']),
                 frames=row['frames'], sampled=result['sampled_frames'], face_frames=result['face_frames'],
                 unanalysed_faces=result['unanalysed_faces'], legacy_face_frames=len(reference),
                 raw_alert_frames=len(hits), legacy_alert_frames=len(hits & legacy),
                 legacy_primary_alert_frames=main_hits, score=baseline['score'],
                 threshold=baseline['threshold'], temporal_score=temporal['score'],temporal_threshold=temporal['threshold'],
                 peak_frame=peak.get('frame_index'), peak_score=peak.get('score'), frame_threshold=peak.get('threshold'),
                 max_gap_seconds=result['max_sample_gap_seconds'], **full)
    notes = []
    if decision in ('FP','FN') or (row['label']=='fake' and local and not alert):
        if not detected or not reference:
            stage = '定位待查'
        elif local and not alert:
            stage = '局部提示'
        elif full.get('dense_mean') is not None and (full['dense_mean']>=baseline['threshold'])!=alert:
            stage = '采样敏感'
        elif full.get('phase_available') and full['phase_positive'] != int(alert)*full['phase_available']:
            stage = '起点敏感'
        elif hits:
            stage = '整片汇总' if main_hits else '采样与汇总'
        elif full.get('dense_alert_frames'):
            stage = '采样待查'
        else:
            stage = '逐帧低分' if full else '采样帧低分'
        # A temporal hint is not a product-level miss and is only a supplemental request.
        issue = ('request' if decision=='TP' else 'false_positive' if decision=='FP' else 'false_negative')
        label = row.get('generator') or '原片'
        agg = f"{baseline['score']:.4f}" if reference else '无脸'
        reason = (f"RTFS-10K {label}，仅有整片标签。采样 {stats['sampled']}/{row['frames']} 帧，"
                  f"其中 {stats['face_frames']} 帧见脸。基线 {len(reference)} 帧主脸均分 {agg}，阈值 {baseline['threshold']:.4f}。"
                  f"单脸越阈 {len(hits)} 帧，基线主脸中 {main_hits} 帧。"
                  + ('有局部提示。' if local else '无局部提示。'))
        if peak:
            reason += f"定位至采样最高分帧 {peak['frame_index']}，分数 {peak['score']:.4f}，不代表此帧有伪造标注。"
        if full:
            reason += f"逐帧复查越阈 {full['dense_alert_frames']} 帧，其中未采到 {full['dense_unsampled_alert_frames']} 帧。"
            if full['dense_mean'] is not None:
                reason += f"逐帧主脸均分 {full['dense_mean']:.4f}，仅供诊断。"
            if full['phase_available']:
                reason += (f"另换 8 种等间隔起点，均分范围 {full['phase_min']:.4f} 至 {full['phase_max']:.4f}，"
                           f"{full['phase_positive']} 组达到整片阈值。")
        else:
            reason += '未逐帧排查，不能排除采样遗漏。'
        stats['stage'] = stage
        notes.append(triage(row,'manipulation',issue,stage,reason,detail=idx,frame=peak.get('frame_index',0)))
    return stats, notes


def audit(include_video=True):
    names = ['local','photos','conditions'] + (['video'] if include_video else [])
    raw, cases, index = {}, [], []
    photo_rows, faces, locations, videos = [], [], [], []
    fixed = defaultdict(dict)
    with (OUT / 'fixed-crop.csv').open(encoding='utf-8-sig') as stream:
        for record in csv.DictReader(stream):
            fixed[record['sample_id']][record['task']] = record
    if include_video:
        from field_dense import panel
        controls = {v['sample_id'] for v in panel(list(samples(['video'])))}
    for row in samples(names):
        key = row['sample_id']
        result = result_for(row)
        raw[key] = result
        if row['task']=='location':
            metrics, notes = audit_boxes(row,result)
            locations.append(dict(sample_id=key, **metrics))
        elif result['media_type']=='video':
            metrics, notes = video(row,result)
            group = 'preselected' if key in controls else 'error' if metrics['outcome'] in ('FP','FN') else ''
            if group and 'dense_frames' not in metrics:
                raise ValueError('Missing sequential pass '+key)
            metrics['dense_selection'] = group
            videos.append(metrics)
        else:
            parent = row.get('parent')
            metrics, detail, notes = photo(row,result,raw[parent] if parent else None,fixed.get(key))
            photo_rows.extend(metrics)
            faces.extend(detail)
        if notes:
            sample_id = 'field-20261227-'+key
            cases.append(dict(sample_id=sample_id, path=row['path'], result=result, notes=notes))
            for i,note in enumerate(notes):
                index.append(dict(案例编号=case_code(note_id(sample_id,i)),问题=LABELS['issue'][note['case']['issue']],
                                  任务=LABELS['task'][note['task']],场景=note['case']['scene'],来源=row['source'],
                                  同源组=row['group'],样本=key,标注=row['label'],依据=note['reason']))
    write_table('photos.csv',photo_rows)
    write_table('faces.csv',faces)
    write_table('cases.csv',index)
    save_json(OUT/'locations.json',locations)
    if include_video:
        if len(controls) != 12:
            raise ValueError('Expected all six preselected dense pairs')
        pairs = defaultdict(dict)
        for v in videos:
            if v['label'] in pairs[v['group']]:
                raise ValueError('Duplicate label in video group')
            pairs[v['group']][v['label']] = v
        contrast = []
        for group, pair in pairs.items():
            real, fake = pair['real'], pair['fake']
            contrast.append(dict(group=group, stratum=fake['stratum'], generator=fake['generator'],
                real=real['sample_id'], fake=fake['sample_id'], real_score=real['score'], fake_score=fake['score'],
                change=fake['score']-real['score'] if None not in (real['score'],fake['score']) else None,
                real_status=real['outcome'], fake_status=fake['outcome'], original=real['path'], swapped=fake['path']))
        write_table('pairs.csv',contrast)
        write_table('videos.csv',videos)
    dest = OUT / ('cases.jsonl' if include_video else 'photo-cases.jsonl')
    dest.write_text(''.join(json.dumps(x,ensure_ascii=False,allow_nan=False)+'\n' for x in cases), encoding='utf-8')
    summary = dict(samples=len(raw), records=len(cases), notes=len(index), issues=Counter(r['问题'] for r in index))
    for name,entries in [('photos',photo_rows),('video',videos)]:
        groups = defaultdict(Counter)
        for item in entries:
            groups['|'.join([item['source'],item['condition'],item['task'],item['label']])][item['outcome']] += 1
        summary[name] = groups
    save_json(OUT / ('summary.json' if include_video else 'photo-summary.json'),summary)
    print({k:v for k,v in summary.items() if k not in ('photos','video')})


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--photos-only',action='store_true')
    audit(not parser.parse_args().photos_only)
