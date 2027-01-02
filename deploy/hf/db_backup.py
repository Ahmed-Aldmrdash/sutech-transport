"""Keep the Space's local Postgres in a private Hugging Face dataset, so data survives restarts.

  python db_backup.py restore   # before migrations: load the latest dump if there is one
  python db_backup.py loop      # in the background: dump every BACKUP_EVERY seconds when changed

Needs HF_TOKEN (a write token, set as a Space secret). The dataset is SUWAY_BACKUP_REPO, or
<Space owner>/suway-db-backup, created private on first use. Without a token nothing happens.
TEST deployment only.
"""
import hashlib
import os
import subprocess
import sys
import time

from huggingface_hub import HfApi, hf_hub_download
from huggingface_hub.utils import EntryNotFoundError, RepositoryNotFoundError

TOKEN = os.environ.get("HF_TOKEN", "")
OWNER = os.environ.get("SPACE_AUTHOR_NAME", "")
REPO = os.environ.get("SUWAY_BACKUP_REPO") or (f"{OWNER}/suway-db-backup" if OWNER else "")
DB = ["-h", "127.0.0.1", "-U", "suway", "-d", "suway"]
DUMP = "/tmp/suway.dump"
FILE = "suway.dump"
EVERY = int(os.environ.get("BACKUP_EVERY", "120"))


def log(msg: str) -> None:
    print(f"[backup] {msg}", flush=True)


def restore() -> None:
    try:
        path = hf_hub_download(REPO, FILE, repo_type="dataset", token=TOKEN, local_dir="/tmp/restore")
    except (EntryNotFoundError, RepositoryNotFoundError):
        log("no backup yet: starting with a fresh database")
        return
    subprocess.run(["pg_restore", *DB, "--clean", "--if-exists", "--no-owner", path], check=False)
    log("database restored from the last backup")


def loop() -> None:
    api = HfApi(token=TOKEN)
    api.create_repo(REPO, repo_type="dataset", private=True, exist_ok=True)
    last = ""
    while True:
        time.sleep(EVERY)
        try:
            # Plain-format dump hashes the same when nothing changed (custom format embeds a time).
            sql = subprocess.run(["pg_dump", *DB, "--no-owner"], check=True, capture_output=True).stdout
            digest = hashlib.sha256(sql).hexdigest()
            if digest == last:
                continue
            subprocess.run(["pg_dump", *DB, "--no-owner", "-Fc", "-f", DUMP], check=True)
            api.upload_file(path_or_fileobj=DUMP, path_in_repo=FILE, repo_id=REPO, repo_type="dataset",
                            commit_message="backup")
            last = digest
            log("saved")
        except Exception as exc:  # noqa: BLE001 - keep trying on the next round
            log(f"failed: {type(exc).__name__}: {exc}")


if __name__ == "__main__":
    if not TOKEN or not REPO:
        log("HF_TOKEN not set: data is kept only until the Space restarts")
        sys.exit(0)
    {"restore": restore, "loop": loop}[sys.argv[1]]()
