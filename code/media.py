"""Local evidence from original cards and decoded frames. OCR text is observational."""
import hashlib
import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from functools import lru_cache

import cv2
import numpy as np

HERE = Path(__file__).parent


@lru_cache(maxsize=200)
def digest(path, size, stamp):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fingerprint(path):
    info = path.stat()
    return digest(path, info.st_size, info.st_mtime_ns)


def sample_windows(segments, duration):
    """Use original asset coordinates. Never sample a gap between played intervals."""
    windows = sorted({(r["segment_start_ms"], min(r["segment_end_ms"], duration)) for r in segments})
    if not windows:
        windows = [(0, duration)]
    points = set()
    for start, end in windows:
        if 0 <= start < end:
            points.update([start+(end-start)//2, start+min(150,(end-start)//4)])
            points.update(range(start+500, end, max(1000,(end-start)//10)))
    return sorted(points), windows


def analyze_frame(frame):
    h,w = frame.shape[:2]
    center = frame[h//4:3*h//4, w//4:3*w//4]
    hsv = cv2.cvtColor(center, cv2.COLOR_BGR2HSV)
    hue,sat,value=cv2.split(hsv)
    def coverage(lo,hi):
        return round(100*float(((hue>=lo)&(hue<=hi)&(sat>70)&(value>65)).mean()),2)
    return dict(width=w, height=h, brightness=int(hsv[:,:,2].mean()),
                purple_pct=coverage(121,156), green_pct=coverage(34,86),
                red_pct=coverage(0,9)+coverage(171,179),
                dark_pct=round(100*float((hsv[:,:,2]<85).mean()),1),
                light_pct=round(100*float((hsv[:,:,2]>200).mean()),1))


def decode(path, segments):
    if path.suffix.lower() in (".png", ".jpeg", ".jpg"):
        frame = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
        if frame is not None:
            yield {}, frame
        return
    if path.suffix.lower() != ".mp4":
        return
    video = cv2.VideoCapture(str(path))
    try:
        fps = video.get(cv2.CAP_PROP_FPS)
        if fps <= 0:
            return
        duration = round(video.get(cv2.CAP_PROP_FRAME_COUNT)*1000/fps)
        times, windows = sample_windows(segments, duration)
        for ms in times:
            video.set(cv2.CAP_PROP_POS_MSEC, ms)
            ok, frame = video.read()
            if not ok:
                continue
            actual = round(video.get(cv2.CAP_PROP_POS_MSEC))
            if any(a <= actual < b for a,b in windows):
                yield dict(ms=actual, windows=windows, served_window=bool(segments)), frame
    finally:
        video.release()


def _ocr(folder, entries):
    powershell = shutil.which("powershell.exe")
    if not powershell:
        return
    script = (HERE / "ocr.ps1").read_text(encoding="utf8")
    try:
        cmd = [powershell, "-NoProfile", "-NonInteractive", "-Command",
               "& { " + script + "\n} '" + str(folder).replace("'", "''") + "'"]
        out = subprocess.run(cmd, capture_output=True, encoding="utf8", timeout=180, check=True)
        for line in out.stdout.splitlines():
            row = json.loads(line)
            entries[int(row["id"])]["ocr"] = row["text"]
    except (OSError, subprocess.SubprocessError, ValueError, KeyError):
        return  # Absent OCR stays unknown, never use it as proof of absence.


class Media:
    def __init__(self, root, cache=HERE/"cache"/"media"):
        self.root, self.cache = Path(root), Path(cache)
        self.cache.mkdir(exist_ok=True, parents=True)

    def inspect(self, bundles):
        index, pending, entries = {}, {}, []
        with tempfile.TemporaryDirectory() as tmp:
            for b in bundles:
                did = b["delivery"]["delivery_id"]
                frames = index[did] = []
                for card, name in enumerate((b["ad"]["media_path"] or "").splitlines(), 1):
                    path = (self.root/name).resolve()
                    if not path.is_relative_to((self.root/"media").resolve()) or not path.is_file():
                        continue
                    segments = b["video_segment_metrics"]
                    bounds = [(r["segment_start_ms"],r["segment_end_ms"]) for r in segments]
                    sha = fingerprint(path)
                    key = hashlib.sha256(str((sha,sorted(bounds),"local-v4")).encode()).hexdigest()
                    target = self.cache / (key+".json")
                    if target.exists():
                        rows = json.loads(target.read_text(encoding="utf8"))
                    elif target in pending:
                        rows = pending[target]
                    else:
                        rows = pending[target] = []
                        for info, frame in decode(path, segments):
                            meta = dict(info, **analyze_frame(frame), sha256=sha, ocr=None)
                            scale=min(3,1400/max(frame.shape[:2]))
                            frame=cv2.resize(frame,None,fx=scale,fy=scale,interpolation=cv2.INTER_CUBIC)
                            cv2.imencode(".png", frame)[1].tofile(str(Path(tmp)/f"{len(entries)}.png"))
                            rows.append(meta)
                            entries.append(meta)
                    frames.append((card, rows))
            if entries:
                _ocr(tmp, entries)
            for target, rows in pending.items():
                if rows and all(f["ocr"] is not None for f in rows):
                    with tempfile.NamedTemporaryFile(dir=self.cache,delete=False,mode="w",encoding="utf8") as tmp:
                        json.dump(rows,tmp)
                    Path(tmp.name).replace(target)
        return {did: [dict(f, card=i) for i,rows in cards for f in rows] for did,cards in index.items()}
