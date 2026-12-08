"""The four model roles on one OpenAI-compatible server: selection, receipts, the memory writer and
embeddings. Offline: a fake HTTP session answers like a server (SSE for a stream, JSON for a completion)."""
import contextlib
import copy
import json
from pathlib import Path
import tempfile
import threading
import unittest

from memory.service import MemoryRuntime
from brain.roles import register_roles
from brain.inflight import InflightMeter
from brain.llm import ROLES
from tests._context_support import fake_context
from hearthside import config as app_config

ROOT = Path(__file__).resolve().parents[1]

BASE = 'http://127.0.0.1:1234/v1'
SMALL, BIG = 'small-model', 'big-model'


class Response:
    def __init__(self, lines=None, data=None):
        self.lines, self.body = lines or [], data
        self.encoding = 'utf-8'

    def raise_for_status(self):
        pass

    def iter_lines(self, decode_unicode=True):
        return iter(self.lines)

    def json(self):
        return copy.deepcopy(self.body)

    def close(self):
        pass


def stream(*chunks, usage=None):
    lines = ['data: ' + json.dumps({'choices': [{'delta': {'content': chunk}}]}) for chunk in chunks]
    lines.append('data: ' + json.dumps({'choices': [{'finish_reason': 'stop', 'delta': {}}]}))
    if usage:
        lines.append('data: ' + json.dumps({'usage': usage, 'choices': []}))
    lines.append('data: [DONE]')
    return Response(lines=lines)


def usage(prompt=100, completion=20):
    return {'prompt_tokens': prompt, 'completion_tokens': completion, 'total_tokens': prompt + completion}


class HTTP:
    def __init__(self):
        self.responses, self.calls = [], []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.responses.pop(0)


class RoleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / 'config').mkdir()
        self.document = {'base_url': BASE,
                         'models': [{'name': SMALL}, {'name': BIG}],
                         'selections': {role: SMALL for role in ROLES}}
        self.save()
        self.memory = MemoryRuntime(self.root / 'data/memory/live', lambda events, chunk: {'native': True},
                                    lambda texts, task: [[1.] + [0.] * 767 for t in texts])
        self.http = HTTP()
        self.embedded = []
        self.local = threading.local()
        self.local.turn_id = ''
        self.ctx = fake_context(self.root, app=None, socketio=None, http=self.http,
                                jsonify=lambda value: value, active_lock=threading.RLock())
        self.ctx.pick_stream = lambda p, c, **kw: iter(['native'])
        self.ctx.openai_messages = lambda p, **kw: [{'role': 'system', 'content': p.get('system', '')},
                                                    {'role': 'user', 'content': p['user_content']}]
        self.ctx.parse_surface_response = lambda raw: [{'speech': raw.split('reply: ')[-1]}]
        self.ctx.parse_response = lambda raw: [{'speech': 'hello' if 'hello' in raw else ''}]
        self.ctx.embed = lambda texts, task: self.embedded.append((list(texts), task)) or \
                                             [[1.] + [0.] * 767 for _ in texts]

        @contextlib.contextmanager
        def scope(phase, turn_id='', **kwargs):
            yield
        self.scope = scope
        self.manager = None

    def tearDown(self):
        self.memory.close()
        self.tmp.cleanup()

    def save(self):
        app_config.write_section("llm", self.document, self.root)

    def install(self):
        self.manager = register_roles(self.ctx, self.memory, InflightMeter(), self.scope, self.local)
        return self.manager

    def test_install_has_no_calls_and_populates_defaults(self):
        manager = self.install()
        self.assertEqual(self.http.calls, [])
        self.assertEqual(self.ctx.default_surface_model, SMALL)
        self.assertEqual(self.ctx.default_deep_model, SMALL)
        self.assertEqual(self.ctx.default_thinking_model, SMALL)
        self.assertEqual(set(manager.get()['options']), set(ROLES))
        self.assertEqual(set(self.ctx.available_models), {SMALL, BIG})
        self.assertEqual(manager.get()['base_url'], BASE)
        self.assertEqual(manager.get()['transport'], 'llm')

    def test_selection_is_whitelisted_atomic_and_persistent(self):
        manager = self.install()
        choices = {role: BIG for role in ROLES}
        manager.set(choices)
        self.assertEqual(self.ctx.default_surface_model, BIG)
        self.assertEqual(app_config.read_section("llm", self.root)['selections'], choices)
        with self.assertRaises(ValueError):
            manager.set(dict(choices, surface='arbitrary:model'))
        self.assertEqual(manager.get()['selections'], choices)

    def test_a_model_name_typed_by_hand_joins_the_configuration(self):
        manager = self.install()
        manager.ensure_models(['listed-by-hand', SMALL])
        self.assertIn('listed-by-hand', manager.options['deep'])
        document = app_config.read_section("llm", self.root)
        self.assertIn({'name': 'listed-by-hand'}, document['models'])
        manager.set({role: 'listed-by-hand' for role in ROLES})
        self.assertEqual(self.ctx.default_deep_model, 'listed-by-hand')

    def test_busy_conversation_and_memory_queue_reject_switch(self):
        manager = self.install()
        self.ctx.active['turn'] = {}
        with self.assertRaises(RuntimeError):
            manager.set(manager.selections)
        self.ctx.active.clear()
        self.memory.archive({'id': 'x', 'time': '2026-09-26T10:00:00', 'user': 'Remember Nessa',
                             'assistant': 'Okay'})
        with self.assertRaises(RuntimeError):
            manager.set(manager.selections)

    def test_think_mode_filler_counts_as_surface_speech(self):
        # CONTRACT (PromptOptimized): a think-mode filler is spoken, so it is first audible speech.
        self.install()
        self.http.responses.append(stream('status: ok\nmode: think\nreply: private handoff', usage=usage()))
        list(self.ctx.pick_stream({'user_content': 'Hi', '_f_phase': 'surface'},
                                    self.ctx.available_models[SMALL]))
        archived = json.loads(next((self.root / 'data/memory/llm_receipts').glob('*.json')).read_text())
        self.assertIsNotNone(archived['timing']['first_speech_s'])

    def test_memory_writer_preserves_quote_validation_and_source_time(self):
        self.install()
        fact = {'id': 'one', 'text': 'The user knows Nessa.', 'source_ids': ['source1'],
                'quotes': [{'source_id': 'source1', 'speaker': 'user', 'quote': 'I know Nessa'}],
                'date': '2026-09-26', 'source_kind': 'user', 'entities': ['Nessa'], 'subject': 'user',
                'predicate': 'knows', 'value': 'Nessa', 'status': 'active', 'valid_from': None, 'valid_to': None,
                'supersedes': [], 'replaces_prior': False, 'fact_type': 'user_fact'}
        invalid = copy.deepcopy(fact)
        invalid['id'] = 'two'
        invalid['quotes'][0]['quote'] = 'Fabricated quote'
        self.http.responses.append(Response(data={'choices': [{'message': {'content': json.dumps(
            {'facts': [fact, invalid]})}, 'finish_reason': 'stop'}], 'usage': usage()}))
        result = self.memory.extract_fn([{'id': 'source1', 'time': '2026-09-26T10:00:00', 'user': 'I know Nessa',
                                          'assistant': 'Fine.'}], 'chunk01')
        self.assertEqual(len(result['facts']), 1)
        self.assertEqual(result['facts'][0]['date'], '2026-09-26T10:00:00')
        self.assertEqual(result['facts'][0]['conversation_date'], '2026-09-26')
        self.assertEqual(len(result['rejected']), 1)
        self.assertEqual(len(list((self.memory.folder / 'quarantine').glob('*.json'))), 1)
        self.assertIn('facts', self.http.calls[0][1]['json']['messages'][0]['content'])

    def test_embeddings_are_the_local_embedder(self):
        self.install()
        vectors = self.memory.embed_fn(['Who is Nessa?'], 'query')
        self.assertEqual(len(vectors), 1)
        self.assertEqual(vectors[0][0], 1)
        self.assertEqual(self.embedded, [(['Who is Nessa?'], 'query')])
        self.assertEqual(self.http.calls, [])


if __name__ == '__main__':
    unittest.main()
