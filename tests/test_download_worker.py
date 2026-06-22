from __future__ import annotations

import tempfile
import unittest
from unittest.mock import patch

from gui.workers import DownloadWorker, WorkerConfig


class FakeYtdlpClient:
    created = False
    download_called = False

    def __init__(self, **_: object) -> None:
        FakeYtdlpClient.created = True

    def request_cancel(self) -> None:
        pass

    def download(self, *_: object, **__: object) -> object:
        FakeYtdlpClient.download_called = True
        raise AssertionError("download should not start after pre-run pause")


class DownloadWorkerTests(unittest.TestCase):
    def test_pause_requested_before_client_download_prevents_download_start(self) -> None:
        FakeYtdlpClient.created = False
        FakeYtdlpClient.download_called = False
        results: list[dict] = []

        with tempfile.TemporaryDirectory() as tmp, patch("gui.workers.YtdlpClient", FakeYtdlpClient):
            worker = DownloadWorker(
                WorkerConfig(
                    task_id="task-1",
                    url="https://example.invalid/video",
                    output_dir=tmp,
                ),
                workspace=tmp,
            )
            worker.completed_signal.connect(lambda _task_id, payload: results.append(payload))

            worker.request_pause()
            worker.run()

        self.assertFalse(FakeYtdlpClient.created)
        self.assertFalse(FakeYtdlpClient.download_called)
        self.assertEqual(results[-1]["status"], "paused")


if __name__ == "__main__":
    unittest.main()
