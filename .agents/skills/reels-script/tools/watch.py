# -*- coding: utf-8 -*-
"""Посмотреть ролик: ссылка или файл → скачанное видео, ключевые кадры, речь с таймкодами, данные площадки.

  python3 tools/watch.py <ссылка|файл>                  # весь ролик: кадры + речь
  python3 tools/watch.py <ссылка> --browser chrome      # Instagram не отдал без входа — берём вход из браузера
  python3 tools/watch.py <ссылка|файл> --start 0 --end 4   # хук плотнее (первые 3–4 с)
  python3 tools/watch.py <файл> --at 1.5,7.2            # + кадры в конкретные моменты
  python3 tools/watch.py <файл> --no-speech             # только кадры (быстрее)

Скрипт лежит внутри скилла и работает сам по себе: в проекте (Codex, Claude Code) и в облаке ChatGPT.
Ссылки: Instagram Reels, TikTok, YouTube / Shorts, VK и др. (yt-dlp; закрытые и удалённые ролики не скачать).
Нужное (yt-dlp, faster-whisper, ffmpeg) ставит сам при первом запуске; модель речи (~500 МБ) качается один раз.

Результат — папка input/<имя>/ в проекте (или ./input/<имя>/ рядом, если проекта нет):
  video.mp4        скачанный ролик (если передан файл — он не копируется)
  frames/*.jpg     ключевые кадры: первый кадр + склейки + равномерно
  sheet.jpg        все кадры одной картинкой
  transcript.txt   речь с таймкодами + сплошной текст
  meta.json        автор, просмотры, лайки, дата — что отдала площадка
  report.md        всё вместе — его и печатает скрипт
"""
import argparse, hashlib, json, os, re, shutil, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PKGS = ["yt-dlp", "faster-whisper", "av<19", "imageio-ffmpeg"]


def find_root():
    """Корень проекта сценариста — папка с profile.md выше скрипта; иначе текущая папка."""
    d = HERE
    for _ in range(6):
        if os.path.exists(os.path.join(d, "profile.md")):
            return d
        d = os.path.dirname(d)
    return os.getcwd()


ROOT = find_root()
VENV = os.path.join(ROOT, ".venv")
VENV_PY = os.path.join(VENV, "Scripts", "python.exe") if os.name == "nt" else os.path.join(VENV, "bin", "python")


def _have(*mods):
    try:
        for m in mods:
            __import__(m)
        return True
    except ImportError:
        return False


def _reexec(py):
    sys.exit(subprocess.call([py, os.path.abspath(__file__)] + sys.argv[1:]))


def ensure_deps(speech):
    mods = ["yt_dlp"] + (["faster_whisper"] if speech else [])
    if _have(*mods) and (shutil.which("ffmpeg") or _have("imageio_ffmpeg")):
        return
    in_venv = os.path.abspath(sys.prefix) == os.path.abspath(VENV)
    if not in_venv and os.path.exists(VENV_PY):           # в проекте уже есть своё окружение — работаем в нём
        _reexec(VENV_PY)
    print("Первый запуск: ставлю скачивание и распознавание речи (1–3 минуты)…", flush=True)
    pip = [sys.executable, "-m", "pip", "install", "-q", "--disable-pip-version-check"] + PKGS
    if subprocess.call(pip) == 0:
        return
    if in_venv:
        raise SystemExit("Не получилось поставить зависимости — пришлите текст ролика, сценарист справится и без видео.")
    subprocess.check_call([sys.executable, "-m", "venv", VENV])   # системный Python не даёт ставить пакеты
    subprocess.check_call([VENV_PY, "-m", "pip", "install", "-q", "--disable-pip-version-check"] + PKGS)
    _reexec(VENV_PY)


def ffmpeg_exe():
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")


def fmt(t):
    return f"{int(t // 60):02d}:{t % 60:04.1f}"


def slug(s):
    s = re.sub(r"[^\w-]+", "-", s.lower(), flags=re.U).strip("-")
    return s[:40] or "video"


class _Quiet:
    def debug(self, msg): pass
    def info(self, msg): pass
    def warning(self, msg): pass
    def error(self, msg): pass


def download(url, out, browser, ff):
    import yt_dlp
    dst = os.path.join(out, "video.mp4")
    opts = {
        "logger": _Quiet(), "quiet": True, "no_warnings": True, "noprogress": True, "noplaylist": True,
        # одним файлом со звуком, не выше 1280 — без склейки дорожек; иначе лучшее с объединением в mp4
        "format": "b[ext=mp4][height<=1280]/b[ext=mp4]/bv*[height<=1280]+ba/b",
        "merge_output_format": "mp4", "outtmpl": os.path.join(out, "video.%(ext)s"),
        "ffmpeg_location": ff,
    }
    if browser:
        opts["cookiesfrombrowser"] = (browser,)
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        path = ydl.prepare_filename(info)
    if not os.path.exists(path):
        path = os.path.splitext(path)[0] + ".mp4"
    if path != dst and os.path.exists(path):
        os.replace(path, dst)
    meta = {k: info.get(k) for k in ("title", "uploader", "channel", "duration", "view_count", "like_count",
                                       "comment_count", "channel_follower_count", "upload_date", "webpage_url")}
    meta["description"] = (info.get("description") or "")[:1000]
    return dst, {k: v for k, v in meta.items() if v not in (None, "")}


def probe(ff, video):
    """Длительность, размер кадра и поворот — из вывода ffmpeg (ffprobe может не быть)."""
    err = run([ff, "-hide_banner", "-i", video]).stderr
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", err)
    dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else 0.0
    m = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", err)
    w, h = (int(m.group(1)), int(m.group(2))) if m else (0, 0)
    r = re.search(r"rotation of (-?[\d.]+)", err) or re.search(r"rotate\s*:\s*(-?\d+)", err)
    if r and abs(int(float(r.group(1)))) % 180 == 90:
        w, h = h, w
    return dur, w, h


def pick_times(ff, video, t0, t1, n, thr=0.22):
    """Первый кадр + склейки (смена сцены) + равномерная сетка → n моментов, не ближе 0.5 с друг к другу."""
    err = run([ff, "-hide_banner", "-ss", str(t0), "-to", str(t1), "-i", video, "-vf",
               f"scale=320:-2,select='gt(scene,{thr})',showinfo", "-an", "-f", "null", "-"]).stderr
    cuts = [t0 + float(x) + 0.2 for x in re.findall(r"pts_time:([\d.]+)", err)]
    grid = [t0 + (t1 - t0) * (k + .5) / n for k in range(n)]
    if len(cuts) > n:
        cuts = [cuts[int(i * len(cuts) / n)] for i in range(n)]
    out = []
    for t in sorted([t0 + 0.05] + cuts + grid):
        if t < t1 and all(abs(t - x) >= 0.5 for x in out):
            out.append(t)
    while len(out) > n:
        gaps = [(out[i + 1] - out[i - 1], i) for i in range(1, len(out) - 1)]
        out.pop(min(gaps)[1])
    return out, len(cuts)


def budget(d):
    return 16 if d <= 30 else 24 if d <= 60 else 40 if d <= 180 else 60


def sheet(ff, frames, out, vertical):
    if not frames:
        return None
    cols = 6 if vertical else 4
    rows = (len(frames) + cols - 1) // cols
    with tempfile.TemporaryDirectory() as td:
        for i, fp in enumerate(frames):
            shutil.copy(fp, os.path.join(td, f"{i + 1:04d}.jpg"))
        run([ff, "-v", "error", "-y", "-start_number", "1", "-i", os.path.join(td, "%04d.jpg"),
             "-vf", f"scale=240:-2,tile={cols}x{rows}:padding=4", "-frames:v", "1", out])
    return out if os.path.exists(out) else None


def speech(video, lang, model_name, t0, t1):
    from faster_whisper import WhisperModel
    model = WhisperModel(model_name, device="cpu", compute_type="int8")
    segments, info = model.transcribe(video, language=lang, vad_filter=True)
    segs = [(s.start, s.end, s.text.strip()) for s in segments
            if s.text.strip() and s.end >= t0 and s.start <= t1]
    return segs, info.language


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src", help="ссылка на ролик или путь к файлу")
    ap.add_argument("--browser", help="вход в Instagram из браузера: chrome, safari, firefox, edge, opera")
    ap.add_argument("--start", type=float, default=0)
    ap.add_argument("--end", type=float)
    ap.add_argument("--at", default="", help="доп. кадры: 1.5,7,12.4 (сек)")
    ap.add_argument("--frames", type=int, help="сколько кадров (по умолчанию — по длине ролика)")
    ap.add_argument("--width", type=int, default=540, help="ширина кадров; 1024 — читать мелкий текст")
    ap.add_argument("--lang", default=None, help="язык речи (ru, en…); по умолчанию определяется сам")
    ap.add_argument("--model", default=os.environ.get("WHISPER_MODEL", "small"),
                    help="small (по умолчанию), base — быстрее и грубее, medium — точнее и медленнее")
    ap.add_argument("--no-speech", action="store_true", help="без расшифровки речи")
    ap.add_argument("--out", help="своя папка для результата")
    a = ap.parse_args()
    ensure_deps(not a.no_speech)
    ff = ffmpeg_exe()

    is_url = re.match(r"^https?://", a.src) is not None
    if is_url:
        m = re.search(r"/(?:reel|reels|p|shorts|video)/([\w-]+)", a.src) or re.search(r"[?&]v=([\w-]+)", a.src)
        name = slug(m.group(1) if m else a.src.split("//", 1)[-1])
    else:
        if not os.path.exists(a.src):
            raise SystemExit(f"Файл не найден: {a.src}")
        name = slug(os.path.splitext(os.path.basename(a.src))[0]) + "-" + hashlib.md5(a.src.encode()).hexdigest()[:4]
    out = a.out or os.path.join(ROOT, "input", name)
    os.makedirs(os.path.join(out, "frames"), exist_ok=True)

    meta = {}
    if is_url:
        video = os.path.join(out, "video.mp4")
        if os.path.exists(video) and os.path.exists(os.path.join(out, "meta.json")):
            meta = json.load(open(os.path.join(out, "meta.json"), encoding="utf-8"))
        else:
            print("Скачиваю ролик…", flush=True)
            try:
                video, meta = download(a.src, out, a.browser, ff)
            except Exception as e:  # yt-dlp бросает разные ошибки — человеку важен один исход
                msg = re.sub(r"^ERROR:\s*", "", str(e).splitlines()[0])[:200]
                hint = ("" if a.browser or "instagram.com" not in a.src else
                        "Если в браузере выполнен вход в Instagram — повторите с --browser chrome (safari, firefox…).\n")
                raise SystemExit(f"НЕ СКАЧАЛОСЬ: {msg}\n{hint}Или скачайте ролик любым загрузчиком и пришлите файл, "
                                 f"или пришлите текст ролика.")
    else:
        video = os.path.abspath(a.src)

    dur, w, h = probe(ff, video)
    if not dur:
        dur = float(meta.get("duration") or 0)
    t0, t1 = max(0.0, a.start), min(dur, a.end or dur) if dur else (a.end or 60.0)
    focused = a.start > 0 or a.end is not None
    n = a.frames or (min(int((t1 - t0) * 2), 30) if focused else budget(t1 - t0))
    n = max(1, min(n, int((t1 - t0) * 2) or 1))
    times, ncuts = pick_times(ff, video, t0, t1, n)
    times = sorted(set(times + [float(x) for x in a.at.split(",") if x.strip()]))

    fdir = os.path.join(out, "frames")
    for f in os.listdir(fdir):
        os.remove(os.path.join(fdir, f))
    frames = []
    for i, t in enumerate(times):
        fp = os.path.join(fdir, f"{i + 1:02d}_{t:06.2f}s.jpg")
        run([ff, "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", video, "-frames:v", "1",
             "-vf", f"scale={a.width}:-2", "-q:v", "3", fp])
        if os.path.exists(fp):
            frames.append((t, fp))
    sh = sheet(ff, [fp for _, fp in frames], os.path.join(out, "sheet.jpg"), h > w)

    lines, text, lang = [], "", None
    if not a.no_speech:
        print(f"Распознаю речь (модель {a.model})…", flush=True)
        try:
            segs, lang = speech(video, a.lang, a.model, t0, t1)
            lines = [f"[{fmt(s)}–{fmt(e)}] {t}" for s, e, t in segs]
            text = " ".join(t for _, _, t in segs)
        except Exception as e:
            lines = [f"(речь не распознана: {str(e)[:120]})"]
    meta.update({"duration": round(dur, 1), "size": f"{w}x{h}", "cuts": ncuts})
    if lang:
        meta["language"] = lang
    if text:
        meta["words"] = len(text.split())
    json.dump(meta, open(os.path.join(out, "meta.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    open(os.path.join(out, "transcript.txt"), "w", encoding="utf-8").write(
        "\n".join(["## По времени"] + (lines or ["(без расшифровки)"]) + ["", "## Сплошной текст", text]) + "\n")

    info = [f"- {k}: {meta[k]}" for k in ("uploader", "view_count", "like_count", "comment_count", "upload_date", "title")
            if k in meta]
    rep = [f"# Просмотр: {a.src}", "",
           f"- длительность **{dur:.1f} с**, кадр {w}×{h}{' (вертикальный)' if h > w else ''}",
           f"- склеек в отрезке {fmt(t0)}–{fmt(t1)}: **{ncuts}** → средний шот {((t1 - t0) / max(1, ncuts + 1)):.1f} с",
           *info,
           f"- видео: `{video}`", f"- все кадры одной картинкой: `{sh}`", "",
           "## Кадры (открой sheet.jpg или каждый кадр)", ""] + [f"- t={fmt(t)} `{fp}`" for t, fp in frames] + \
          ["", "## Речь", ""] + (lines or ["(без расшифровки)"]) + (["", "## Сплошной текст", "", text] if text else [])
    open(os.path.join(out, "report.md"), "w", encoding="utf-8").write("\n".join(rep) + "\n")
    print("\n".join(rep))
    print(f"\nСохранено: {out}")


if __name__ == "__main__":
    main()
