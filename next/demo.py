"""Offline, synthetic demonstration. No subprocess, credentials or remote I/O."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from atomflow.adapters import FakeExecutor, SqliteJournal, snapshot_folder
from atomflow.core import Scope, Session, TaskSpec


def main():
    with TemporaryDirectory() as temp:
        root = Path(temp)
        folder = root / 'input'
        folder.mkdir()
        (folder / 'main.py').write_text('print(42)', encoding='utf-8')
        package = snapshot_folder(folder)
        server = FakeExecutor()
        server.lose_reply = True
        scope = Scope('demo', 'sandbox')
        db = root / 'demo.sqlite'
        with closing(SqliteJournal(db)) as journal:
            ui = Session(scope, journal, server, monotonic)
            intent = ui.prepare('example', TaskSpec('hello', ('python', 'main.py')), package)
            print('Offline demo | simulated Python job | digest', intent.digest[:12])
            print('Simulated lost reply:', ui.confirm(intent, package).state)
            ui.close()
        with closing(SqliteJournal(db)) as journal:
            ui = Session(scope, journal, server, monotonic)
            [(run, _)] = ui.history()
            print('Reopened journal:', ui.reconcile(run.request_id).state)
            server.finish(run, b'42\n')
            print('Observed:', ui.reconcile(run.request_id).state)
            result = root / 'result.txt'
            result.write_bytes(ui.collect(run.request_id))
            print('Simulated output:', result.read_text().strip(), '| launches:', server.starts)


if __name__ == '__main__':
    main()
