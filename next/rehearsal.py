"""One offline approval per preview. No SSH adapter or persistent database."""
from time import monotonic
from atomflow.adapters import FakeExecutor, SqliteJournal, snapshot_folder
from atomflow.core import Scope, Session


class Rehearsal:
    def __init__(self):
        self.journal = SqliteJournal()
        self.executor = FakeExecutor()
        self.session = Session(Scope('offline','local'), self.journal,self.executor,monotonic)
        self.pending = None

    def prepare(self, folder, spec, required):
        self.pending = None
        package = snapshot_folder(folder)
        if not set(required).issubset(dict(package.files)):
            raise ValueError('Inputs changed')
        intent = self.session.prepare('模拟节点',spec,package)
        self.pending = (folder,intent)
        return intent, len(package.files), sum(len(b) for _,b in package.files)

    def confirm(self):
        if not self.pending:
            raise ValueError('Missing approval')
        folder,intent = self.pending
        self.pending = None
        return self.session.confirm(intent,snapshot_folder(folder))

    def close(self):
        self.session.close()
        self.journal.close()
