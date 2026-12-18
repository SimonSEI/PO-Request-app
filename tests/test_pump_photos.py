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


def scene(seed, size=(160, 120)):
    """A distinct, sharp still (stripes in a seeded pattern), so curation sees real, different photos."""
    from PIL import Image, ImageDraw
    import random
    rnd = random.Random(seed)
    image = Image.new('RGB', size, (rnd.randint(60, 200), rnd.randint(60, 200), rnd.randint(60, 200)))
    draw = ImageDraw.Draw(image)
    for _ in range(25):
        x0, y0 = rnd.randint(0, size[0]), rnd.randint(0, size[1])
        draw.rectangle([x0, y0, x0 + rnd.randint(5, 40), y0 + rnd.randint(5, 40)],
                       fill=(rnd.randint(0, 255), rnd.randint(0, 255), rnd.randint(0, 255)))
    buf = io.BytesIO()
    image.save(buf, format='JPEG', quality=90)
    return buf.getvalue()


class TopPhotosTest(unittest.TestCase):
    def setUp(self):
        import tempfile, shutil
        self.folder = tempfile.mkdtemp(prefix='pump_photos_')
        self.addCleanup(lambda: shutil.rmtree(self.folder, ignore_errors=True))
        self.conn = memory_db()

    def shown(self):
        return [p['id'] for p in F.list_photos(self.conn, 1) if not p['hidden']]

    def save(self, raw, **kw):
        return F.save_photo(self.conn, self.folder, case_id=1, raw=raw, **kw)['photo']['id']

    def test_a_job_shows_at_most_five_and_the_rest_are_hidden_not_deleted(self):
        ids = [self.save(scene(i), source='interval') for i in range(12)]
        self.assertEqual(len(self.shown()), F.TOP_PHOTOS)
        self.assertEqual(len(F.list_photos(self.conn, 1)), 12)  # all still there
        self.assertEqual(len(F.list_photos(self.conn, 1, include_hidden=False)), F.TOP_PHOTOS)
        self.assertTrue(set(self.shown()) <= set(ids))

    def test_photos_asked_about_tapped_or_marked_relevant_win_and_black_frames_never_show(self):
        black = self.save(jpeg('black', (160, 120)), source='interval')
        autos = [self.save(scene(i), source='interval') for i in range(8)]
        asked = self.save(scene(100), source='interval', caption='What fault is this?')
        tapped = self.save(scene(101), source='tap')
        F.set_flags(self.conn, autos[0], relevant=True)
        shown = self.shown()
        self.assertNotIn(black, shown)
        for pid in (asked, tapped, autos[0]):
            self.assertIn(pid, shown)
        self.assertEqual(len(shown), F.TOP_PHOTOS)

    def test_near_duplicates_are_shown_once(self):
        self.save(scene(1), source='tap')
        self.save(scene(1), source='tap')  # same frame tapped twice
        self.save(scene(2), source='tap')
        self.assertEqual(len(self.shown()), 2)

    def test_a_persons_choice_wins(self):
        ids = [self.save(scene(i), source='interval') for i in range(8)]
        extra = next(i for i in ids if i not in self.shown())
        F.set_flags(self.conn, extra, hidden=False)  # un-hidden by a person: shown, even as a 6th
        self.assertIn(extra, self.shown())
        best = next(i for i in self.shown() if i != extra)
        F.set_flags(self.conn, best, hidden=True)  # hidden by a person: stays hidden through new stills
        for i in range(20, 24):
            self.save(scene(i), source='tap', caption='look at this')
        self.assertNotIn(best, self.shown())
        self.assertIn(extra, self.shown())

    def test_the_december_clear_out_hides_every_existing_photo_once(self):
        conn = sqlite3.connect(':memory:')
        conn.row_factory = sqlite3.Row
        conn.execute('CREATE TABLE pump_cases (id INTEGER PRIMARY KEY, title TEXT, client_name TEXT, site TEXT, '
                     'jobber_property_id TEXT, status TEXT)')
        conn.execute("INSERT INTO pump_cases (id, title) VALUES (1, 'Pump')")
        conn.execute("""CREATE TABLE pump_photos (id INTEGER PRIMARY KEY AUTOINCREMENT, case_id INTEGER NOT NULL,
                          created_at TEXT NOT NULL, device_name TEXT DEFAULT '', caption TEXT DEFAULT '',
                          source TEXT DEFAULT 'tap', width INTEGER DEFAULT 0, height INTEGER DEFAULT 0,
                          byte_size INTEGER DEFAULT 0, sha TEXT DEFAULT '', rel_path TEXT DEFAULT '',
                          thumb_path TEXT DEFAULT '', fingerprint TEXT DEFAULT '', lat REAL, lng REAL,
                          relevant INTEGER DEFAULT 0, hidden INTEGER DEFAULT 0, for_invoice INTEGER DEFAULT 0,
                          reviewed INTEGER DEFAULT 0, reviewed_at TEXT DEFAULT '', reviewer_note TEXT DEFAULT '')""")
        for _ in range(30):  # the old photos, as on the Hodges job
            conn.execute("INSERT INTO pump_photos (case_id, created_at, source) VALUES (1, '2026-12-11 14:06', 'interval')")
        F.ensure_tables(conn)
        rows = conn.execute('SELECT hidden, archived FROM pump_photos').fetchall()
        self.assertEqual(len(rows), 30)  # nothing deleted
        self.assertTrue(all(r['hidden'] and r['archived'] for r in rows))
        conn.execute("UPDATE pump_photos SET hidden=0 WHERE id=1")  # a person un-hides one later...
        F.ensure_tables(conn)  # ...and a restart doesn't hide it again
        self.assertEqual(conn.execute('SELECT hidden FROM pump_photos WHERE id=1').fetchone()['hidden'], 0)
        # new stills after the clear-out are curated as usual; the archived ones stay hidden
        import tempfile, shutil
        folder = tempfile.mkdtemp(prefix='pump_photos_')
        self.addCleanup(lambda: shutil.rmtree(folder, ignore_errors=True))
        new = F.save_photo(conn, folder, case_id=1, raw=scene(7), source='tap')['photo']['id']
        shown = [r['id'] for r in conn.execute('SELECT id FROM pump_photos WHERE hidden=0')]
        self.assertIn(new, shown)
        self.assertEqual(conn.execute('SELECT COUNT(*) FROM pump_photos WHERE archived=1 AND hidden=1').fetchone()[0], 29)


if __name__ == '__main__':
    unittest.main()
