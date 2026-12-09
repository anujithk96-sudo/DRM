import os
import re
import time
from urllib.parse import urlparse


def get_source_tag(url: str) -> str:
    """Return SONYLIV tag for SonyLIV URLs."""
    host = (urlparse(url or "").hostname or "").lower().removeprefix("www.")
    if host.endswith("sonyliv.com"):
        return "SONYLIV"
    return "SONYLIV"


def parse_episode_details(title: str):
    """Best-effort SxxExx / season-episode parser from a media title."""
    raw = (title or "Video").strip()
    patterns = [
        r"(?i)(?:^|[ ._\-])S(\d{1,2})[ ._\-]*E(\d{1,3})(?:[ ._\-]+(.*))?$",
        r"(?i)(?:^|[ ._\-])Season[ ._\-]*(\d{1,2})[ ._\-]+Episode[ ._\-]*(\d{1,3})(?:[ ._\-]+(.*))?$",
        r"(?i)(?:^|[ ._\-])(\d{1,2})x(\d{1,3})(?:[ ._\-]+(.*))?$",
    ]
    season = episode = None
    ep_title = raw
    for pat in patterns:
        m = re.search(pat, raw)
        if m:
            season, episode = int(m.group(1)), int(m.group(2))
            ep_title = (m.group(3) or "Episode").strip(" ._-:") or "Episode"
            break
    if season is None:
        m = re.search(r"(?i)(?:season|s)[ ._-]*(\d{1,2})", raw)
        season = int(m.group(1)) if m else 1
    if episode is None:
        m = re.search(r"(?i)(?:episode|ep|e)[ ._-]*(\d{1,3})", raw)
        episode = int(m.group(1)) if m else 1
    series = re.sub(
        r"(?i)[ ._-]*(?:S\d{1,2}[ ._-]*E\d{1,3}|Season[ ._-]*\d{1,2}[ ._-]+Episode[ ._\-]*\d{1,3}|\d{1,2}x\d{1,3}).*$",
        "",
        raw,
    ).strip(" ._-")
    if not series:
        series = raw
    return series or "Unknown Serial", season, episode, ep_title


def normalize_media_title(title: str, url: str = "", metadata: dict = None) -> str:
    """Build a stable Series SxxExx Episode Title from extractor metadata and SonyLIV URL slugs."""
    metadata = metadata or {}
    raw_title = str(title or metadata.get("title") or "Video").strip()
    series = (
        metadata.get("series")
        or metadata.get("series_title")
        or metadata.get("show")
        or metadata.get("show_name")
    )
    season = metadata.get("season_number") or metadata.get("season")
    episode = metadata.get("episode_number") or metadata.get("episode_num")
    episode_title = metadata.get("episode") or raw_title

    if isinstance(episode_title, (int, float)):
        episode_title = raw_title

    # SonyLIV promo/movie pages often have no season or episode metadata.
    # Never manufacture S01E01 (or infer an episode from a numeric URL ID).
    if "sonyliv.com" in (url or "").lower():
        has_explicit_episode = bool(
            season
            and episode
            or re.search(
                r"(?i)(?:\bS\d{1,2}\s*E\d{1,3}\b|\bSeason\s*\d+\s+Episode\s*\d+\b|\b\d{1,2}x\d{1,3}\b)",
                raw_title,
            )
        )
        if not has_explicit_episode:
            return raw_title

    parsed_series, parsed_season, parsed_episode, parsed_title = parse_episode_details(raw_title)
    if not season:
        season = parsed_season
    if not episode:
        episode = parsed_episode
    if not series:
        series = parsed_series
    if not episode_title or episode_title == raw_title:
        episode_title = parsed_title

    try:
        season = max(1, int(season or 1))
    except (TypeError, ValueError):
        season = 1
    try:
        episode = max(1, int(episode or 1))
    except (TypeError, ValueError):
        episode = 1

    return f"{series} S{season:02d}E{episode:02d} {episode_title}".strip()


def generate_stylish_filename(title: str, resolution: str, extension: str = "mp4", url: str = "") -> str:
    """Build a release-style filename while preserving real SonyLIV episode/promo titles."""
    def clean(value):
        value = re.sub(r"[\s\-_.,():'\[\]]+", ".", str(value or "Unknown"))
        return re.sub(r"[^A-Za-z0-9.]+", ".", value).strip(".") or "Unknown"

    res = str(resolution or "best")
    if res == "best":
        res = "1080p"
    if res == "audio":
        res = "AUDIO"
    source = get_source_tag(url)
    codec = "AAC" if res == "AUDIO" else "AAC2.0.H.264"
    ext = (extension or "mp4").lstrip(".")

    if source == "SONYLIV":
        # The extractor title already contains the real SxxExx marker for episodes.
        # Promos retain their actual title; no fake episode number is added.
        return f"{clean(title)}.{clean(res)}.SONYLIV.WEB-DL.{codec}-Shitij.{ext}"

    series, season, episode, episode_title = parse_episode_details(title)
    return f"{clean(series)}.S{season:02d}E{episode:02d}.{clean(episode_title)}.{clean(res)}.{source}.WEB-DL.{codec}-Shitij.{ext}"


def build_full_caption(title: str, quality: str, size: int, elapsed: float, url: str) -> str:
    source = get_source_tag(url)

    if source == "SONYLIV":
        raw_title = (title or "Video").strip()

        episode_patterns = [
            r"(?i)^(.*?)\s+S(\d{1,2})\s*E(\d{1,3})(?:[ ._-]+(.*))?$",
            r"(?i)^(.*?)\s+Season\s*(\d{1,2})\s+Episode\s*(\d{1,3})(?:[ ._-]+(.*))?$",
            r"(?i)^(.*?)\s+(\d{1,2})x(\d{1,3})(?:[ ._-]+(.*))?$",
        ]
        match = None
        for pattern in episode_patterns:
            match = re.search(pattern, raw_title)
            if match:
                break

        if match:
            series_name = match.group(1).strip(" ._-") or raw_title
            season_no = int(match.group(2))
            episode_no = int(match.group(3))
            episode_name = (match.group(4) or f"Episode {episode_no}").replace(".", " ").strip(" ._-")
            if not episode_name:
                episode_name = f"Episode {episode_no}"

            return (
                f"🎬 **Serial Name:** {series_name}\n"
                f"📺 **Episode:** S{season_no:02d}E{episode_no:02d} - {episode_name}\n"
                f"📊 **Quality:** {quality}\n"
                f"📦 **Size:** {format_size(size)}\n"
                f"🌐 **Website:** SonyLIV"
            )

        return (
            f"🎬 **Title:** {raw_title}\n"
            f"🎞 **Type:** Promo Clip\n"
            f"📊 **Quality:** {quality}\n"
            f"📦 **Size:** {format_size(size)}\n"
            f"🌐 **Website:** SonyLIV"
        )

    series, season, episode, episode_title = parse_episode_details(title)
    return (
        f"🎬 **Serial Name:** {series}\n"
        f"📺 **Episode Title:** {episode_title}\n"
        f"📊 **Quality:** {quality}\n"
        f"📦 **Size:** {format_size(size)}\n"
        f"📚 **Season:** {season}\n"
        f"🎞 **Episode:** {episode}\n"
        f"🌐 **Website:** {source}\n"
        f"⏱ **Time Taken:** {format_duration(int(elapsed))}"
    )


# --- Attached Usage / Flow Blocks ---

normalized_title = normalize_media_title(
    info.get("title", "Unknown"), url=url, metadata=info
)

v_info = VideoInfo(
    title=normalized_title,
    duration=info.get("duration", 0),
    thumbnail=info.get("thumbnail", ""),
    url=url,
    formats=unique_formats,
    description=info.get("description", "")[:300],
    webpage_url=info.get("webpage_url", url),
    video_id=str(info.get("id", f"vid_{int(time.time())}")),
    width=int(info.get("width") or 1920),
    height=int(info.get("height") or 1080),
)
return v_info, None


ext = os.path.splitext(result.file_path)[1].lstrip(".") or "mp4"

safe_name = generate_stylish_filename(title, "best", ext, url=url)

target_path = os.path.join(downloader.output_dir, safe_name)

caption = build_full_caption(
    title, "best", result.file_size,
    time.time() - record_started, url
)


extension = os.path.splitext(result.file_path)[1].lstrip(".") or settings.get("format_preference", "mp4") or "mp4"

actual_quality = selected_quality if selected_quality != "best" else (f"{info.height}p" if info.height else "best")

filename = generate_stylish_filename(
    info.title, actual_quality, extension, url=item_url
)

caption = build_full_caption(
    info.title, actual_quality, result.file_size,
    episode_elapsed, item_url
)


format_ext = settings["format_preference"]

stylish_filename = generate_stylish_filename(
    video_info.title, quality_label, format_ext, url=url
)

stylish_filepath = os.path.join(
    downloader.output_dir, stylish_filename
)

caption = build_full_caption(
    video_info.title, quality_label,
    result.file_size, time.time() - start_time, url
)
