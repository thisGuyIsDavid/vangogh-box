import datetime
from app.utils.RealtimeDatabase import RealtimeDatabase
from rethinkdb import r
from app import realtime_database

class ObjectWithStatus:

    def __init__(self, **kwargs):
        self.name = kwargs.get('name')

        #    Set through method
        self.status: str = kwargs.get('default_status', 'OFF')
        self.when_updated: datetime.datetime = datetime.datetime.now()
        self.set_status(self.status)

        self.setup()

    def setup(self):
        pass

    def set_status(self, status: str):
        print('Setting Status to', status)
        realtime_database.set_status(
            self.name, status
        )
        status_from_db = realtime_database.get_status(
            self.name
        )
        self.status = status_from_db.get('status')
        self.when_updated = datetime.datetime.fromisoformat(
            status_from_db.get('when_updated')
        )

    def get_status(self):
        return self.status

    def get_seconds_from_update(self):
        return datetime.datetime.now() - self.when_updated
