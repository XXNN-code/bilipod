import time

from tinydb import Query, TinyDB
from tinydb.storages import MemoryStorage

from src.bilipod.bp_class import Episode, Pod
from src.bilipod.executing.clean import clean_expired_episodes

DAY = 86400


def _episode(bvid, data_dir, downloaded_at=None):
    episode = Episode(
        bvid=bvid,
        format="audio",
        quality="low",
        data_dir=data_dir,
        base_url="http://localhost",
    )
    episode.status = "downloaded"
    episode.downloaded_at = downloaded_at
    episode.size = 5
    episode.pubdate = int(downloaded_at or time.time())
    episode.image = "https://example.com/cover.jpg"
    episode.duration = "1:00"
    episode.description = "desc"
    return episode


def _setup(tmp_path):
    media_dir = tmp_path / "media"
    media_dir.mkdir()
    db = TinyDB(storage=MemoryStorage)
    pod_tbl = db.table("pod")
    episode_tbl = db.table("episode")
    pod = Pod(
        feed_id="feed.test",
        data_dir=tmp_path,
        base_url="http://localhost",
        title="test",
        description="test feed",
        link="https://example.com",
        author="tester",
        cover_art="https://example.com/cover.jpg",
        category="Technology",
        subcategories=[],
        episodes=[],
    )
    pod_tbl.insert(pod.to_dict())
    return pod_tbl, episode_tbl


def test_clean_expired_episodes_deletes_only_old_files(tmp_path):
    pod_tbl, episode_tbl = _setup(tmp_path)
    now = time.time()
    old = _episode("BVOLD", tmp_path, downloaded_at=now - 4 * DAY)
    fresh = _episode("BVIEW", tmp_path, downloaded_at=now - 1 * DAY)
    for episode in (old, fresh):
        episode.location.write_text("audio", encoding="utf-8")
        episode_tbl.insert(episode.to_dict())
    pod_tbl.update(
        {
            "episodes": [
                {
                    "bvid": episode.bvid,
                    "title": episode.bvid,
                    "pubdate": int(now),
                    "description": "desc",
                    "duration": "1:00",
                    "image": "https://example.com/cover.jpg",
                    "explicit": "no",
                }
                for episode in (old, fresh)
            ]
        },
        Query().feed_id == "feed.test",
    )

    deleted = clean_expired_episodes(
        episode_tbl, pod_tbl, tmp_path, retention_days=3, now=now
    )

    assert deleted == [old.location]
    assert not old.location.exists()
    assert fresh.location.exists()
    assert episode_tbl.search(Query().bvid == "BVOLD")[0]["status"] == "expired"
    assert episode_tbl.search(Query().bvid == "BVIEW")[0]["status"] == "downloaded"
    feed_xml = (tmp_path / "test.xml").read_text(encoding="utf-8")
    assert "BVOLD" not in feed_xml
    assert "BVIEW" in feed_xml


def test_clean_expired_episodes_falls_back_to_file_mtime(tmp_path):
    pod_tbl, episode_tbl = _setup(tmp_path)
    now = time.time()
    episode = _episode("BVMTIME", tmp_path)
    episode.location.write_text("audio", encoding="utf-8")
    episode_tbl.insert(episode.to_dict())
    old_mtime = now - 10 * DAY
    episode.location.touch()
    import os

    os.utime(episode.location, (old_mtime, old_mtime))

    deleted = clean_expired_episodes(
        episode_tbl, pod_tbl, tmp_path, retention_days=3, now=now
    )

    assert deleted == [episode.location]
    assert not episode.location.exists()


def test_clean_expired_episodes_disabled_keeps_files(tmp_path):
    pod_tbl, episode_tbl = _setup(tmp_path)
    now = time.time()
    episode = _episode("BVKEEP", tmp_path, downloaded_at=now - 30 * DAY)
    episode.location.write_text("audio", encoding="utf-8")
    episode_tbl.insert(episode.to_dict())

    assert clean_expired_episodes(episode_tbl, pod_tbl, tmp_path, None, now=now) == []
    assert clean_expired_episodes(episode_tbl, pod_tbl, tmp_path, 0, now=now) == []
    assert episode.location.exists()
