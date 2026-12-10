"""Field-photo storage, flags, review selection, and pump-site matching. No network."""

import io
import os
import sqlite3
import unittest

import pump_photos as F


def jpeg(color, size=(80, 60)):
    from PIL import Image
    buf = io.BytesIO()
    Image.new('RGB', size, color).save(buf, format='JPEG', quality=90)
    return buf.getvalue()


def memory_db():
    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    conn.execute('''CREATE TABLE pump_cases (
                      id INTEGER PRIMARY KEY, title TEXT, client_name TEXT, site TEXT,
                      jobber_property_id TEXT, status TEXT)''')
    conn.execute("INSERT INTO pump_cases (id, title, client_name, site, jobber_property_id, status) "
                 "VALUES (1, 'Pump 2', 'Autumn Woods', '100 Lake Dr, Naples', 'prop-1', 'open')")
    conn.execute("INSERT INTO pump_cases (id, title, client_name, site, jobber_property_id, status) "
                 "VALUES (2, 'Pump 1', 'Autumn Woods', '100 Lake Dr, Naples', 'prop-1', 'open')")
    F.ensure_tables(conn)
    return conn


class PhotoStoreTest(unittest.TestCase):
    def test_module_has_no_delete_and_no_model_client(self):
        with open(F.__file__, encoding='utf-8') as fh:
            src = fh.read().lower()
        self.assertNotIn('delete from pump_photos', src)
        self.assertNotIn('delete from pump_sites', src)
        self.assertNotIn('delete from pump_tech_messages', src)
        for banned in ('anthropic', 'openai', 'api.x.ai', 'grok'):
            self.assertNotIn(banned, src)

    def test_compress_keeps_a_legible_still_and_rejects_video(self):
        jpeg_bytes, thumb, width, height, finger = F.compress_still(jpeg('white', (3000, 2000)))
        self.assertLessEqual(max(width, height), F.MAX_EDGE)
        self.assertGreaterEqual(min(width, height), 1000)
        self.assertTrue(jpeg_bytes.startswith(b'\xff\xd8'))
        self.assertTrue(thumb.startswith(b'\xff\xd8'))
        self.assertEqual(len(finger), 256)
        with self.assertRaises(ValueError):
            F.compress_still(b'\x00\x00\x00\x18ftypisom' + b'\x00' * 32)
        with self.assertRaises(ValueError):
            F.compress_still(b'not a photo')

    def test_interval_duplicate_is_skipped_and_a_tap_is_kept(self):
        conn = memory_db()
        folder = self._dir()
        first = F.save_photo(conn, folder, case_id=1, raw=jpeg('navy'), source='interval', device_name='Tech iPhone',
                             caption='nameplate', lat=26.1, lng=-81.8)
        again = F.save_photo(conn, folder, case_id=1, raw=jpeg('navy'), source='interval')
        tapped = F.save_photo(conn, folder, case_id=1, raw=jpeg('navy'), source='tap', caption='tapped')
        self.assertFalse(first['skipped'])
        self.assertTrue(again['skipped'])
        self.assertFalse(tapped['skipped'])
        self.assertEqual(first['photo']['lat'], 26.1)
        photos = F.list_photos(conn, 1)
        self.assertEqual(len(photos), 2)
        self.assertTrue(os.path.isfile(os.path.join(folder, 'pump_photos', '1', f"{first['photo']['id']}.jpg")))

    def test_review_keeps_recent_frames_and_every_tap(self):
        conn = memory_db()
        folder = self._dir()
        ids = []
        colors = ((0, 0, 0), (255, 255, 255), (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0))
        for color in colors:
            saved = F.save_photo(conn, folder, case_id=1, raw=jpeg(color), source='interval')
            self.assertFalse(saved['skipped'], color)
            ids.append(saved['photo']['id'])
        tap = F.save_photo(conn, folder, case_id=1, raw=jpeg((1, 2, 3)), source='tap')['photo']['id']
        chosen = F.choose_review_photos(conn, 1, ids + [tap], recent_n=3)
        self.assertEqual(chosen, ids[-3:] + [tap])

    def test_flags_do_not_remove_the_photo(self):
        conn = memory_db()
        folder = self._dir()
        photo_id = F.save_photo(conn, folder, case_id=1, raw=jpeg('red'), source='upload')['photo']['id']
        flagged = F.set_flags(conn, photo_id, relevant=True, for_invoice=True, hidden=True, note='nameplate')
        self.assertTrue(flagged['relevant'] and flagged['for_invoice'] and flagged['hidden'] and flagged['reviewed'])
        self.assertEqual(flagged['note'], 'nameplate')
        self.assertEqual(len(F.list_photos(conn, 1)), 1)
        self.assertEqual(len(F.list_photos(conn, 1, for_invoice=True)), 1)
        self.assertEqual(F.unreviewed_photos(conn), [])

    def test_thread_steps_and_reply(self):
        conn = memory_db()
        review = F.create_review(conn, case_id=1, request_type='ask', question='No pressure', photo_ids=[],
                                 device_name='Tech iPhone')
        reply = F.reply_to_tech(conn, case_id=1, text='Do these checks:\n1. Lock out the panel\n2. Read the amps',
                                request_id=review['id'])
        self.assertEqual([s['text'] for s in reply['message']['steps']], ['Lock out the panel', 'Read the amps'])
        ticked = F.tick_steps(conn, case_id=1, message_id=reply['message']['id'], done=[1])
        self.assertTrue(ticked['steps'][0]['done'])
        self.assertFalse(ticked['steps'][1]['done'])
        thread = F.thread(conn, 1)
        self.assertEqual([m['role'] for m in thread['messages']], ['tech', 'manager'])
        self.assertFalse(thread['waiting'])
        follow = F.create_review(conn, case_id=1, request_type='followup', question='Amps are 12', photo_ids=[])
        self.assertEqual(follow['question'], 'Amps are 12')
        self.assertTrue(F.thread(conn, 1)['waiting'])

    def test_confirming_a_pump_updates_one_pin_and_matches_it(self):
        conn = memory_db()
        F.confirm_pump_location(conn, case_id=1, lat=26.1000, lng=-81.8000)
        F.confirm_pump_location(conn, case_id=1, lat=26.1002, lng=-81.8002)
        F.confirm_pump_location(conn, case_id=2, lat=26.2500, lng=-81.7000)
        rows = conn.execute('SELECT * FROM pump_sites WHERE case_id=1').fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['source'], 'tech')
        self.assertAlmostEqual(rows[0]['lat'], 26.1002)
        found = F.match_location(conn, 26.1001, -81.8001, geocode=None, lookup_jobber=None)
        self.assertTrue(found['matched'])
        self.assertEqual(found['job']['case_id'], 1)
        self.assertLess(found['job']['distance_m'], 50)
        self.assertTrue(any(a['case_id'] == 2 for a in found['alternatives']) or found['job']['case_id'] == 1)

    def test_coordinate_parsers(self):
        self.assertEqual(F.coordinates_from_jobber({'coordinates': {'latitude': 26.2, 'longitude': -81.7}}), (26.2, -81.7))
        self.assertIsNone(F.coordinates_from_jobber({'street1': '1 Main'}))
        self.assertEqual(F.coordinates_from_census({'result': {'addressMatches': [{'coordinates': {'x': -81.5, 'y': 26.4}}]}}),
                         (26.4, -81.5))
        self.assertIsNone(F.coordinates_from_census({'result': {'addressMatches': []}}))

    def _dir(self):
        import tempfile
        path = tempfile.mkdtemp(prefix='pump_photos_')
        self.addCleanup(lambda: __import__('shutil').rmtree(path, ignore_errors=True))
        return path


if __name__ == '__main__':
    unittest.main()
