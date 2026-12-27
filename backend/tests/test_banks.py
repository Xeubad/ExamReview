"""正式题包必须能完整导入、练习和回导。"""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app
from app.services.questions import CHOICE_TYPES
from conftest import admin_headers


def test_class_import_targets_only_selected_branch():
    with TestClient(app, headers=admin_headers()) as c:
        school = c.post('/api/taxonomy', json={'kind': 'school', 'name': '班级导入测试'}).json()['id']
        other = c.post('/api/taxonomy', json={'kind': 'school', 'name': '班级导入另一校'}).json()['id']
        response = c.post('/api/taxonomy', json={'kind': 'class', 'name': '5班', 'parent_id': school})
        assert response.status_code == 201, response.text
        group = response.json()['id']
        payload = {'questions': [{'subject': 'web', 'term': '2026-2027-1', 'phase': '期末', 'stem': '测试题', 'answer': '答案'}]}
        files = {'file': ('class.json', json.dumps(payload), 'application/json')}
        assert c.post('/api/import', params={'school_id': other, 'class_id': group}, files=files).status_code == 404
        assert c.post('/api/import', params={'class_id': group}, files=files).status_code == 400
        branch = {'school_id': school, 'class_id': group}
        assert c.post('/api/import', params=branch, files=files).json()['imported'] == 1
        assert c.post('/api/import', params={'school_id': school}, files=files).json()['imported'] == 1
        assert c.post('/api/import', params=branch, files=files).json()['imported'] == 0
        tax = c.get('/api/taxonomy').json()
        years = {y['id']: y for y in tax['years']}
        courses = {x['id']: x for x in tax['courses']}
        scopes = {
            item['class_id']: item['question_count']
            for item in tax['branches']
            if years[courses[item['course_id']]['year_id']]['school_id'] == school
        }
        assert scopes == {None: 1, group: 1}
        assert not any(y['school_id'] == other for y in tax['years'])

        class_export = c.get('/api/export', params=branch)
        assert class_export.status_code == 200, class_export.text
        assert len(class_export.json()['questions']) == 1
        assert len(c.get('/api/export', params={'school_id': school}).json()['questions']) == 1
        assert c.get('/api/export', params={'school_id': other, 'class_id': group}).status_code == 404


def test_practice_entire_bank(tmp_path, monkeypatch):
    names = [
        '2026-2027-1-期中.json',
        '2026-2027-1-期末-golang.json',
        '2026-2027-1-期末-web.json',
        '2026-2027-1-期末-数据库原理及应用.json',
    ]
    root = Path(__file__).parents[2] / 'imports'
    missing = [name for name in names if not (root / name).is_file()]
    if missing:
        pytest.skip('本地题包未提供，跳过全库导入回归：' + '、'.join(missing))
    monkeypatch.setattr(db, 'DATABASE_PATH', tmp_path / 'bank.db')
    headers = admin_headers()
    with TestClient(app, headers=headers) as client:
        school = client.get('/api/taxonomy').json()['schools'][0]['id']
        params = {'school_id': school}
        banks = list(zip(names, [200, 216, 225, 63]))
        for name, total in banks:
            path = Path(__file__).parents[2] / 'imports' / name
            files = {'file': (path.name, path.read_bytes(), 'application/json')}
            response = client.post('/api/import', params=params, files=files)
            assert response.status_code == 200, response.text
            assert response.json()['imported'] == total
        with db.connect() as conn:
            scopes = conn.execute('SELECT DISTINCT branch_id, year_id, phase_id FROM questions').fetchall()
        seen = set()
        for scope in scopes:
            query = {'branch_id': scope['branch_id'], 'year_id': scope['year_id'], 'phase_id': scope['phase_id'], 'mode': 'sequential', 'all_questions': True}
            result = client.get('/api/quiz', params=query).json()
            assert len(result['items']) == result['available']
            for question in result['items']:
                assert question['id'] not in seen and question['answer'].strip()
                seen.add(question['id'])
                payload = {'question_id': question['id']}
                if question['type'] in CHOICE_TYPES:
                    assert question['answer_ids']
                    assert set(question['answer_ids']) <= {o['id'] for o in question['options']}
                    payload['answer_ids'] = question['answer_ids']
                else:
                    assert not question['options']
                    payload['is_correct'] = True
                graded = client.post('/api/progress', json=payload)
                assert graded.status_code == 200 and graded.json()['is_correct'], question['id']
        assert len(seen) == 704
        exported = client.get('/api/export', params=params)
        questions = exported.json()['questions']
        finals = [q for q in questions if q['phase'] == '期末']
        assert len(finals) == 504
        assert all(q.get('explanation', '').strip() for q in finals)
        for kind in ('fill', 'code'):
            question = next(q for q in questions if q['type'] == kind)
            with db.connect() as conn:
                qid = conn.execute('SELECT id FROM questions WHERE stem=?', (question['stem'],)).fetchone()[0]
            for correct in (False, True):
                answer = client.post('/api/progress', json={'question_id': qid, 'is_correct': correct})
                assert answer.json()['is_correct'] == correct
        again = client.post('/api/import', params=params, files={'file': ('bank.json', exported.content)})
        assert again.json()['skipped'] == 704
