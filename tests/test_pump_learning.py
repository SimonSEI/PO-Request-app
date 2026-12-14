"""Lessons, weak-spot flags and suggested fixes (pump_learning.py). No network."""

import sqlite3
import unittest

import pump_learning as L
import pump_photos as F


def memory_db():
    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    conn.execute('CREATE TABLE pump_cases (id INTEGER PRIMARY KEY, title TEXT, client_name TEXT, site TEXT, '
                 'jobber_property_id TEXT, status TEXT)')
    for cid, title, client in ((1, '3 hp submersible well 6', 'Hodges'), (2, 'Well 9 submersible', 'Hodges'),
                               (3, 'Lift station VFD', 'Corsa HOA'), (4, 'Booster pump', 'Bonita Bay')):
        conn.execute('INSERT INTO pump_cases (id, title, client_name) VALUES (?,?,?)', (cid, title, client))
    F.ensure_tables(conn)
    L.ensure_tables(conn)
    return conn


class LessonTest(unittest.TestCase):
    def setUp(self):
        self.conn = memory_db()

    def lesson(self, **kw):
        body = {'case_id': 1, 'symptom': 'No pressure, motor hums', 'cause': 'Failed start capacitor',
                'fix': 'Replaced the start capacitor', 'first_check': 'Pulled the pump looking for a broken pipe',
                'faster': 'Test the capacitor at the control box before pulling anything',
                'equipment': '3 hp 230 V single phase submersible, Franklin control box', 'tags': 'no-pressure, capacitor'}
        body.update(kw)
        return L.save_lesson(self.conn, body)

    def test_a_lesson_needs_the_symptom_and_a_cause_or_fix(self):
        with self.assertRaises(ValueError):
            L.save_lesson(self.conn, {'case_id': 1, 'symptom': 'No pressure'})
        with self.assertRaises(ValueError):
            L.save_lesson(self.conn, {'case_id': 99, 'symptom': 'x', 'cause': 'y'})
        saved = self.lesson()
        self.assertEqual((saved['client_name'], saved['tags']), ('Hodges', ['no-pressure', 'capacitor']))

    def test_the_same_visit_updates_its_lesson(self):
        first = self.lesson(review_id=12)
        again = self.lesson(review_id=12, cause='Bad start relay')
        self.assertEqual((again['id'], again['cause'], again['updated']), (first['id'], 'Bad start relay', True))
        self.assertEqual(len(L.recent_lessons(self.conn)), 1)

    def test_matching_lessons_come_first_with_a_reason(self):
        self.lesson()
        L.save_lesson(self.conn, {'case_id': 3, 'symptom': 'VFD overcurrent trip', 'cause': 'Clogged intake screen',
                                  'fix': 'Cleaned the screen', 'equipment': 'Yaskawa VFD', 'tags': ['vfd']})
        same_client = L.find_lessons(self.conn, case_id=2)
        self.assertEqual([l['why'] for l in same_client], ['same client, same equipment'])
        by_symptom = L.find_lessons(self.conn, case_id=4, q='The VFD keeps tripping on overcurrent')
        self.assertEqual(by_symptom[0]['cause'], 'Clogged intake screen')
        self.assertIn('similar symptom', by_symptom[0]['why'])
        self.assertEqual(L.find_lessons(self.conn, case_id=4, q='gate code'), [])
        L.hide_lesson(self.conn, same_client[0]['id'])
        self.assertEqual(L.find_lessons(self.conn, case_id=2), [])
        line = L.lesson_line(by_symptom[0])
        self.assertTrue(line.startswith('VFD overcurrent trip on Yaskawa VFD: Clogged intake screen; fixed by'))


class WeakSpotTest(unittest.TestCase):
    def setUp(self):
        self.conn = memory_db()

    def test_flags_are_counted_once_with_examples(self):
        for _ in range(2):
            L.record_flag(self.conn, {'kind': 'repeat', 'case_id': 1, 'question': 'I just said it was locked out',
                                      'answer': 'Confirm the box is locked out.'})
        L.record_flag(self.conn, {'kind': 'slow', 'case_id': 1, 'question': 'Why?', 'detail': '9100 ms'})
        L.record_flag(self.conn, {'kind': 'mic', 'detail': 'mic-gave-up'})
        with self.assertRaises(ValueError):
            L.record_flag(self.conn, {'kind': 'delete_everything'})
        report = L.weak_spots(self.conn)
        self.assertEqual(report['counts'], {'repeat': 1, 'slow': 1, 'mic': 1})
        self.assertEqual(report['examples']['repeat'][0]['question'], 'I just said it was locked out')
        self.assertEqual(report['labels']['repeat'], 'Tech had to repeat or ask again')

    def test_unanswered_questions_and_how_questions_were_answered(self):
        old = F.datetime.now(F.TZ) - F.timedelta(minutes=30)
        ask = F.create_review(self.conn, case_id=1, request_type='ask', question='Part number?', photo_ids=[])
        self.conn.execute('UPDATE pump_photo_reviews SET created_at=? WHERE id=?',
                          (old.strftime('%Y-%m-%d %H:%M:%S'), ask['id']))
        F.create_review(self.conn, case_id=1, request_type='brief', question='', photo_ids=[])
        F.reply_to_tech(self.conn, case_id=1, request_id=ask['id'], text='Checking.', source='local_ollama', interim=True)
        quick = F.create_review(self.conn, case_id=2, request_type='ask', question='What is this?', photo_ids=[])
        F.reply_to_tech(self.conn, case_id=2, request_id=quick['id'], text='A capacitor.', source='local_ollama')
        report = L.weak_spots(self.conn)
        self.assertEqual([u['question'] for u in report['unanswered']], ['Part number?'])  # not the briefing
        self.assertEqual(report['counts'], {'unanswered': 1})
        self.assertEqual(report['answers'], {'fast_model': 1, 'handed_off': 1, 'pump_manager': 0, 'briefings': 0})
        self.assertEqual(report['handoff_rate'], 0.5)


class FixTest(unittest.TestCase):
    def setUp(self):
        self.conn = memory_db()

    def test_rules_are_short_and_only_used_once_a_person_approves_them(self):
        rule = L.save_fix(self.conn, {'kind': 'qwen_rule', 'title': "Don't repeat lockout",
                                      'change': 'Once the tech says it is locked out, do not remind them again. ' * 20})
        self.assertLessEqual(len(rule['change']), L.RULE_CHARS)
        approved = lambda: [r for r in L.assistant_rules(self.conn) if r['id'] > 0]
        self.assertEqual(approved(), [])
        L.decide_fix(self.conn, rule['id'], 'approved', 'Simon')
        self.assertEqual([r['title'] for r in approved()], ["Don't repeat lockout"])
        L.decide_fix(self.conn, rule['id'], 'dismissed', 'Simon')
        self.assertEqual(approved(), [])
        with self.assertRaises(ValueError):
            L.decide_fix(self.conn, rule['id'], 'deleted', 'Simon')

    def test_house_rule_point_the_camera_not_ask_for_a_photo(self):
        """Dec 2026, the office: don't have it ask the tech to send a photo - say "point me at X and let me see it".
        Always first in the rules the fast model gets, approved or not."""
        rules = L.assistant_rules(self.conn)
        self.assertEqual(rules[0]['id'], -1)
        self.assertIn('Never ask the tech to take or send a photo', rules[0]['rule'])
        self.assertIn('Point the camera at', rules[0]['rule'])
        self.assertLessEqual(len(rules[0]['rule']), L.RULE_CHARS)

    def test_coding_prompts_always_carry_the_standing_rules(self):
        fix = L.save_fix(self.conn, {'kind': 'code', 'title': 'Stop repeated hand-offs', 'problem': 'Loops',
                                     'evidence': '"I just said it was locked out"', 'files': 'local_ai.py',
                                     'change': 'Only one hand-off at a time.', 'priority': 'urgent'})
        self.assertEqual(fix['priority'], 'medium')
        for part in ('Stop repeated hand-offs', 'Evidence from the field', 'local_ai.py', 'Only one hand-off at a time.',
                     'SCADA stays strictly read only', 'no way to delete field photos', 'Never hardcode, log or paste secrets'):
            self.assertIn(part, fix['prompt'])
        same = L.save_fix(self.conn, {'kind': 'code', 'title': 'Stop repeated hand-offs', 'change': 'Better wording.'})
        self.assertEqual((same['id'], same['updated']), (fix['id'], True))

    def test_at_most_twelve_rules_at_once(self):
        for n in range(L.MAX_RULES + 1):
            f = L.save_fix(self.conn, {'kind': 'qwen_rule', 'title': f'Rule {n}', 'change': f'Rule number {n}.'})
            if n < L.MAX_RULES:
                L.decide_fix(self.conn, f['id'], 'approved', 'Simon')
        with self.assertRaises(ValueError):
            L.decide_fix(self.conn, f['id'], 'approved', 'Simon')


if __name__ == '__main__':
    unittest.main()
