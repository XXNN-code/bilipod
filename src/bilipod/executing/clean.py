import time
from pathlib import Path

from tinydb import Query, table

from ..bp_class import Episode, Pod
from ..feed import generate_feed_xml
from ..utils.biliuser import get_episode_list
from ..utils.bp_log import Logger
from ..utils.db_query import query_episode

logger = Logger().get_logger()

DEFAULT_RETENTION_DAYS = 3


def clean_unused_episodes(episode_tbl: table.Table, data_dir: Path):
    media_dir = Path(data_dir) / "media"
    for media in media_dir.iterdir():
        if media.is_file():
            query = episode_tbl.search(Query().location == str(media))
            if not query:
                media.unlink()
                logger.debug(f"Deleted unused episode: {media}")


def clean_untracked_episodes(
    pod_tbl: table.Table,
    episode_tbl: table.Table,
):
    episode_tbl.update({"tracking": False})
    for pod_info in pod_tbl.all():
        pod = Pod.from_dict(pod_info)
        for episode in get_episode_list(pod):
            episode_tbl.update({"tracking": True}, query_episode(episode))

    for episode_info in episode_tbl.search(Query().tracking == False):  # noqa E712
        episode = Episode.from_dict(episode_info)
        if episode.location is not None and episode.location.exists():
            episode.clean()
            logger.debug(f"Deleted untracked episode: {episode.location}")
        episode_tbl.remove(query_episode(episode))

    logger.debug("Cleaned untracked episodes.")


def clean_unused_rss(pod_tbl: table.Table, data_dir):
    data_dir = Path(data_dir)
    for filename in data_dir.glob("*.xml"):
        feed_id1 = filename.stem
        feed_id2 = f"feed.{filename.stem}"
        if not pod_tbl.search(Query().feed_id.one_of([feed_id1, feed_id2])):
            filename.unlink()
            logger.debug(f"Deleted unused RSS file: {filename.stem}")


def _media_timestamp(episode_info: dict, media: Path) -> float | None:
    """Return when an episode file was downloaded, falling back to its mtime."""
    downloaded_at = episode_info.get("downloaded_at")
    if isinstance(downloaded_at, (int, float)) and downloaded_at > 0:
        return float(downloaded_at)
    try:
        return media.stat().st_mtime
    except OSError:
        return None


def _regenerate_feeds(pod_tbl: table.Table, episode_tbl: table.Table) -> None:
    for pod_info in pod_tbl.all():
        try:
            generate_feed_xml(pod=Pod.from_dict(pod_info), episode_tbl=episode_tbl)
        except Exception as e:
            logger.error(f"Failed to regenerate feed after retention cleanup: {e}")


def clean_expired_episodes(
    episode_tbl: table.Table,
    pod_tbl: table.Table,
    data_dir: Path | str,
    retention_days: float | None,
    now: float | None = None,
) -> list[Path]:
    """Delete downloaded media older than ``retention_days``.

    Expired episodes stay in the database with status ``expired`` so the
    startup scan does not download them again while they are still listed in
    the upstream feed. Feed XML files are regenerated afterwards so podcast
    clients stop offering URLs that no longer resolve.
    """
    if not retention_days or retention_days <= 0:
        return []

    media_dir = Path(data_dir) / "media"
    if not media_dir.is_dir():
        return []

    now = time.time() if now is None else now
    cutoff = now - float(retention_days) * 86400
    deleted: list[Path] = []
    known_locations: set[Path] = set()

    for episode_info in episode_tbl.all():
        location = episode_info.get("location")
        if not location:
            continue
        media = Path(location)
        known_locations.add(media)
        if media.parent != media_dir or not media.is_file():
            continue

        created_at = _media_timestamp(episode_info, media)
        if created_at is None or created_at > cutoff:
            continue

        try:
            media.unlink()
        except OSError as e:
            logger.error(f"Failed to delete expired episode {media}: {e}")
            continue

        deleted.append(media)
        episode_tbl.update(
            {"status": "expired", "size": None},
            Query().location == location,
        )
        logger.info(f"Deleted expired episode: {media}")

    # Also drop media files that are no longer tracked by the database.
    for media in media_dir.iterdir():
        if not media.is_file() or media in known_locations:
            continue
        try:
            if media.stat().st_mtime > cutoff:
                continue
            media.unlink()
        except FileNotFoundError:
            continue
        except OSError as e:
            logger.error(f"Failed to delete expired media file {media}: {e}")
            continue
        deleted.append(media)
        logger.info(f"Deleted expired untracked media file: {media}")

    if deleted:
        _regenerate_feeds(pod_tbl, episode_tbl)
        logger.info(f"Retention cleanup removed {len(deleted)} media file(s).")

    return deleted
