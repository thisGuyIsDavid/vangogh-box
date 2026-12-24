from rethinkdb import r
import datetime

STATUS_TABLE = 'statuses'


class RealtimeDatabase:

    def setup(self):
        connection: r = self.get_connection()
        #   Ensure STATUS_TABLE exists.
        status_table_exists = STATUS_TABLE in r.table_list().run(connection)

        #   If STATUS_TABLE does not exist, create.
        if not status_table_exists:
            r.table_create(STATUS_TABLE).run(connection)

        r.table(STATUS_TABLE).insert({'id': 'statuses'}).run(connection)

    def get_connection(self) -> r:
        return r.connect("localhost", 28015)

    def set_status(self, key: str, value: str):
        r.table(STATUS_TABLE).update(
            {
                'id': 'statuses',
                key: {
                    'status': value,
                    'when_updated': datetime.datetime.now().isoformat()
                }
            }
        ).run(
            self.get_connection()
        )

    def get_status(self, key) -> dict:
        response = r.table(STATUS_TABLE).get(
            'statuses'
        ).run(
            self.get_connection()
        )
        return response.get(key)




