"""Measure sparse decoding and review PNG cost on temporary FFmpeg content only.

Each trial runs in a fresh process. No weights, classifier, original media or
history are accessed. Refinement uses fixed candidate scores for timing only.
"""
import argparse
import hashlib
import json
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))


def peak_mib():
    if sys.platform == 'win32':
        import ctypes as ct
        from ctypes.wintypes import DWORD, HANDLE

        class Counters(ct.Structure):
            _fields_ = [('cb', DWORD), ('faults', DWORD), ('peak', ct.c_size_t),
                        ('other', ct.c_size_t * 7)]

        status = Counters()
        status.cb = ct.sizeof(status)
        process = ct.windll.kernel32.GetCurrentProcess
        process.restype = HANDLE
        query = ct.windll.psapi.GetProcessMemoryInfo
        query.argtypes = [HANDLE, ct.POINTER(Counters), DWORD]
        if not query(process(), ct.byref(status), status.cb):
            raise ct.WinError()
        return status.peak / (1024 ** 2)
    import resource
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / (1024 ** 2 if sys.platform == 'darwin' else 1024)


def measure(path, targets, optimized):
    import cv2
    from faceguard import video_decode as decode

    # Both arms issue the exact same seek, read and position checks.
    if not optimized:
        decode.sparse_capture = lambda source: cv2.VideoCapture(str(source))
    capture = decode.sparse_capture(path)
    elapsed = 0.
    pixels = hashlib.sha256()
    try:
        count = decode.frame_count(capture)
        threads = capture.get(cv2.CAP_PROP_N_THREADS) if hasattr(cv2, 'CAP_PROP_N_THREADS') else None
        for index in targets:
            start = time.perf_counter()
            frame = decode.read_frame(capture, index)
            elapsed += time.perf_counter() - start
            pixels.update(frame)
            del frame
    finally:
        capture.release()
    peak = peak_mib()  # Before importing Qt. Includes Python, OpenCV and their native libraries.
    from faceguard.detection import DetailPreviewWorker
    previews = hashlib.sha256()
    messages = []
    displayed = []
    duration = 0.
    with tempfile.TemporaryDirectory() as out:
        for index in targets[:94:16]:
            worker = DetailPreviewWorker(path, dict(frame_index=index), Path(out) / (str(index) + '.png'),
                                         frame_only=optimized)
            worker.failed.connect(messages.append)
            worker.ready.connect(lambda _, frame_path: displayed.append(frame_path))
            start = time.perf_counter()
            worker.run()
            duration += time.perf_counter() - start
        if messages or len(displayed) != len(targets[:94:16]):
            raise RuntimeError(messages)
        for file in displayed:
            previews.update(Path(file).read_bytes())
        files = list(Path(out).glob('*.png'))
        return dict(frames=count, targets=len(targets), threads=threads, seek_read_ms=elapsed * 1000,
                    process_peak_mib=peak, pixel_sha256=pixels.hexdigest(), preview_ms=duration * 1000,
                    previews=len(displayed), preview_sha256=previews.hexdigest(), written_pngs=len(files),
                    written_bytes=sum(f.stat().st_size for f in files))


def benchmark(args):
    import cv2
    from faceguard.inference.video_analysis import coarse_targets, refinement_targets
    size = '1920x1080' if args.full_hd else '960x540'
    coarse, _ = coarse_targets(args.seconds * 25, 25)
    fake = [dict(frame_index=i, faces=[dict(score=.8)]) for i in coarse]
    refined = refinement_targets(args.seconds * 25, 25, fake, .7)
    trials = {'baseline': [], 'optimized': []}
    with tempfile.TemporaryDirectory() as folder:
        clip = Path(folder) / 'temporary.mp4'
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i',
                        f'testsrc2=size={size}:rate=25:duration={args.seconds}', '-c:v', 'libx264',
                        '-threads', '4', '-g', '100', '-bf', '2', '-preset', 'ultrafast',
                        '-crf', '26', '-an', str(clip)], check=True, timeout=180)
        for i in range(args.rounds):
            for mode in (reversed(trials) if i % 2 else trials):
                run = subprocess.run([sys.executable, '-B', __file__, '--worker', mode],
                                     input=json.dumps([str(clip), coarse + refined]), text=True,
                                     stdout=subprocess.PIPE, check=True, timeout=180)
                trials[mode].append(json.loads(run.stdout))
    results = {}
    for key in ('frames', 'targets', 'pixel_sha256', 'preview_sha256', 'previews'):
        values = {t[key] for runs in trials.values() for t in runs}
        if len(values) != 1:
            raise ValueError(f'{key} mismatch')
        results[key] = values.pop()
    if results['frames'] != args.seconds * 25:
        raise ValueError('Unexpected frame count')
    for name, runs in trials.items():
        results[name] = {k: round(statistics.median(r[k] for r in runs), 2)
                         for k in ('seek_read_ms','process_peak_mib','preview_ms','written_pngs','written_bytes')}
        results[name]['threads'] = runs[0]['threads']
    return dict(scope='Synthetic H.264 sparse decode and frame preview only, no model or accuracy test',
                size=size, seconds=args.seconds, opencv=cv2.__version__, rounds=args.rounds,
                coverage=len(coarse), refinement=len(refined), **results, trials=trials)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seconds', type=int, default=120)
    parser.add_argument('--rounds', type=int, default=3)
    parser.add_argument('--full-hd', action='store_true')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--worker', choices=['baseline', 'optimized'], help=argparse.SUPPRESS)
    options = parser.parse_args()
    if options.worker:
        print(json.dumps(measure(*json.load(sys.stdin), options.worker == 'optimized')))
    else:
        if options.rounds < 1 or not 2 <= options.seconds <= 600:
            parser.error('Use at least one round and a duration of 2 to 600 seconds.')
        report = benchmark(options)
        if options.output:
            options.output.parent.mkdir(parents=True, exist_ok=True)
            options.output.write_text(json.dumps(report, indent=2), encoding='utf-8')
        report.pop('trials')
        print(json.dumps(report, indent=2))
