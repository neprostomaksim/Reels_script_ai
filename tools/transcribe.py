# -*- coding: utf-8 -*-
"""Ролик по ссылке или файлу → текст речи для сценариста.

  python3 tools/transcribe.py <ссылка|файл> [--lang ru] [--model small]

Ссылки: Instagram Reels, TikTok, YouTube / Shorts, VK и др. (yt-dlp; закрытые ролики не скачать).
При первом запуске сам создаёт .venv в проекте и ставит yt-dlp + faster-whisper (ffmpeg не нужен),
а модель распознавания (~500 МБ для small) скачивается один раз.

Создаёт input/<имя>/:
  media.*          скачанный ролик (или ничего — если передан файл)
  transcript.txt   текст речи с таймкодами + сплошной текст
  meta.json        длительность, автор, просмотры, лайки — что отдала площадка
"""
import argparse, json, os, re, subprocess, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VENV = os.path.join(ROOT, ".venv")
VENV_PY = os.path.join(VENV, "Scripts", "python.exe") if os.name == "nt" else os.path.join(VENV, "bin", "python")
REQS = os.path.join(ROOT, "requirements.txt")


def ensure_deps():
    """Нет yt-dlp / faster-whisper — ставим их в .venv проекта и перезапускаемся оттуда."""
    try:
        import yt_dlp, faster_whisper  # noqa: F401
        return
    except ImportError:
        pass
    in_venv = os.path.abspath(sys.prefix) == os.path.abspath(VENV)
    if not in_venv and not os.path.exists(VENV_PY):
        print("Первый запуск: ставлю распознавание речи (1–3 минуты)…", flush=True)
        subprocess.check_call([sys.executable, "-m", "venv", VENV])
    py = sys.executable if in_venv else VENV_PY
    subprocess.check_call([py, "-m", "pip", "install", "-q", "--disable-pip-version-check", "-r", REQS])
    if in_venv:
        return
    sys.exit(subprocess.call([VENV_PY, os.path.abspath(__file__)] + sys.argv[1:]))


def slug(s):
    s = re.sub(r"[^\w-]+", "-", s.lower(), flags=re.U).strip("-")
    return s[:50] or "video"


class _Quiet:
    """yt-dlp печатает ERROR сам — глушим, ошибку покажет main() одной строкой."""
    def debug(self, msg): pass
    def info(self, msg): pass
    def warning(self, msg): pass
    def error(self, msg): pass


def download(url, out_dir, browser=None):
    import yt_dlp
    opts = {
        "logger": _Quiet(),
        "quiet": True, "no_warnings": True, "noprogress": True, "noplaylist": True,
        # один файл со звуком — без склейки дорожек, поэтому ffmpeg не нужен
        "format": "ba[ext=m4a]/ba/b[ext=mp4]/b",
        "outtmpl": os.path.join(out_dir, "media.%(ext)s"),
    }
    if browser:  # Instagram без входа часто не отдаёт ролик — берём вход из браузера пользователя
        opts["cookiesfrombrowser"] = (browser,)
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        path = ydl.prepare_filename(info)
    meta = {k: info.get(k) for k in ("title", "uploader", "channel", "duration", "view_count", "like_count",
                                       "comment_count", "channel_follower_count", "upload_date", "webpage_url")}
    meta["description"] = (info.get("description") or "")[:1000]
    return path, {k: v for k, v in meta.items() if v not in (None, "")}


def fmt(t):
    return f"{int(t // 60)}:{int(t % 60):02d}"


def main():
    ensure_deps()
    ap = argparse.ArgumentParser()
    ap.add_argument("src", help="ссылка на ролик или путь к файлу")
    ap.add_argument("--lang", default=None, help="язык речи (ru, en…); по умолчанию определяется сам")
    ap.add_argument("--model", default=os.environ.get("WHISPER_MODEL", "small"),
                    help="small (по умолчанию), base — быстрее и грубее, medium — точнее и медленнее")
    ap.add_argument("--browser", help="взять вход в Instagram из браузера: chrome, safari, firefox, edge, opera")
    a = ap.parse_args()

    is_url = re.match(r"^https?://", a.src) is not None
    if is_url:
        m = re.search(r"/(?:reel|reels|p|shorts|video)/([\w-]+)", a.src) or re.search(r"[?&]v=([\w-]+)", a.src)
        name = slug(m.group(1) if m else a.src.split("//", 1)[-1])
    else:
        if not os.path.exists(a.src):
            sys.exit(f"файл не найден: {a.src}")
        name = slug(os.path.splitext(os.path.basename(a.src))[0])
    out_dir = os.path.join(ROOT, "input", name)
    os.makedirs(out_dir, exist_ok=True)

    meta = {}
    if is_url:
        print("Скачиваю ролик…", flush=True)
        try:
            media, meta = download(a.src, out_dir, a.browser)
        except Exception as e:  # yt-dlp бросает разные ошибки — человеку важен один исход
            msg = re.sub(r"^ERROR:\s*", "", str(e).splitlines()[0])[:200]
            hint = ("" if a.browser or "instagram.com" not in a.src else
                    "Если в браузере выполнен вход в Instagram — повторите с --browser chrome (safari, firefox…).\n")
            sys.exit(f"НЕ СКАЧАЛОСЬ: {msg}\n{hint}Или скачайте ролик вручную в папку input/ и запустите с путём "
                     f"к файлу, или пришлите текст ролика.")
    else:
        media = a.src

    print(f"Распознаю речь (модель {a.model})…", flush=True)
    from faster_whisper import WhisperModel
    model = WhisperModel(a.model, device="cpu", compute_type="int8")
    segments, info = model.transcribe(media, language=a.lang, vad_filter=True)
    segs = [(s.start, s.end, s.text.strip()) for s in segments if s.text.strip()]
    if not segs:
        sys.exit("В ролике не нашлось речи — пришлите текст, который звучит в ролике, или опишите его.")

    text = " ".join(t for _, _, t in segs)
    meta.update({"duration": round(info.duration, 1), "language": info.language, "words": len(text.split())})
    head = [f"# {k}: {v}" for k, v in meta.items() if k != "description"]
    lines = [f"[{fmt(s)}–{fmt(e)}] {t}" for s, e, t in segs]
    out = "\n".join(head + ["", "## По времени"] + lines + ["", "## Сплошной текст", text]) + "\n"
    open(os.path.join(out_dir, "transcript.txt"), "w", encoding="utf-8").write(out)
    json.dump(meta, open(os.path.join(out_dir, "meta.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(out)
    print(f"Сохранено: {os.path.relpath(os.path.join(out_dir, 'transcript.txt'), ROOT)}")


if __name__ == "__main__":
    main()
