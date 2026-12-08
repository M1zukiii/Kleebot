"""Keep mocked API calls out of persistent application budget files."""
from pathlib import Path
import tempfile
import uuid
from unittest.mock import patch

from bot.spend_guard import SpendGuard


def setUpModule():
    global directory, factory
    directory = tempfile.TemporaryDirectory()
    factory = patch.object(SpendGuard, 'from_env', side_effect=lambda:
        SpendGuard(Path(directory.name) / (uuid.uuid4().hex + '.sqlite3')))
    factory.start()


def tearDownModule():
    factory.stop()
    directory.cleanup()
