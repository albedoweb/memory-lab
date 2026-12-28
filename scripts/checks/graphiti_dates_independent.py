#!/usr/bin/env python3
"""Two checks of graphiti-core dates with a scripted model. Usage: SCRIPT obs1|obs2|obs2bulk GRAPHITI_INSTALL WORKDIR
GRAPHITI_INSTALL holds venv/, neo4j/, jre/ (only read). WORKDIR gets all data, config, logs. Run with the venv
python, flags -I -B, from an empty environment (env -i). Neo4j and the fake model listen on 127.0.0.1 only."""
import ast, asyncio, hashlib, json, logging, os, re, shutil, signal, socket, subprocess, sys, threading, time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

os.environ.update(GRAPHITI_TELEMETRY_ENABLED='false', EMBEDDING_DIM='64')
import dotenv
dotenv.load_dotenv = lambda *a, **k: False  # no .env file may bring a key in

mode, install, work = sys.argv[1], os.path.abspath(sys.argv[2]), os.path.abspath(sys.argv[3])
BOLT = 17691
UTC = timezone.utc
T = datetime(2026, 3, 1, tzinfo=UTC)

# ---------------- scripted world ----------------
# episode text -> (entities, facts); a fact is (source, target, relation, text, valid_at or 'REF', invalid_at or None)
EP = {
    'berlin': ('Alice lives in Berlin.', ['Alice', 'Berlin'], ('Alice', 'Berlin', 'LIVES_IN', 'Alice lives in Berlin', 'REF', None)),
    'paris': ('Alice has moved out of Berlin and now lives in Paris.', ['Alice', 'Paris'],
              ('Alice', 'Paris', 'LIVES_IN', 'Alice now lives in Paris', 'REF', None)),
    'engineer': ('Alice is an engineer at Acme.', ['Alice', 'Acme'],
                 ('Alice', 'Acme', 'WORKS_AT', 'Alice is an engineer at Acme', 'REF', None)),
    'manager': ('Alice is no longer an engineer at Acme; she is a manager there now.', ['Alice', 'Acme'],
                ('Alice', 'Acme', 'WORKS_AT', 'Alice is now a manager at Acme', 'REF', None)),
}
# the same two facts, with different start dates written in the text
for key, base, day in [('berlin_dated', 'berlin', '2025-01-01'), ('paris_dated', 'paris', '2026-02-01')]:
    text, names, fact = EP[base]
    EP[key] = (f'Since {day}: {text}', names, fact[:3] + (f'{fact[3]} since {day}', day + 'T00:00:00Z', None))
RENT = 'Alice rents Flat Nine from 1 April 2026 until 1 March 2027.'
for key, start, end in [('bad', '2026-04-01', '2026-03-01'),        # model wrote the wrong end year
                        ('good', '2026-04-01', '2027-03-01'),       # right answer, end in the future
                        ('goodpast', '2026-04-01', '2026-10-01'),   # ordered, end in the past
                        ('badfuture', '2027-06-01', '2027-03-01')]:  # inverted, both after today
    EP[key] = (f'{RENT} [{key}]', ['Alice', 'Flat Nine'],
               ('Alice', 'Flat Nine', 'RENTS', f'Alice rents Flat Nine ({key})',
                start + 'T00:00:00Z', end + 'T00:00:00Z'))
# pairs that cannot both be true: the judge names them in either direction
CONTRA = [{EP['berlin'][2][3], EP['paris'][2][3]}, {EP['berlin_dated'][2][3], EP['paris_dated'][2][3]},
          {EP['engineer'][2][3], EP['manager'][2][3]}]
FACT = {e[2][3]: e[2] for e in EP.values()}
CALLS, UNEXPECTED, PROMPTS = [], [], {}


def iso(s):
    return datetime.fromisoformat(s.strip().replace('Z', '+00:00')).isoformat()


def current_episode(prompt):
    block = re.search(r'<(CURRENT[_ ]MESSAGES?|TEXT)>(.*?)</\1>', prompt, re.S)
    hay = block.group(2) if block else prompt
    hits = [v for v in EP.values() if v[0] in hay]
    hits = [v for v in hits if not any(v[0] != o[0] and v[0] in o[0] for o in hits)]  # a dated text holds the plain one
    if len(hits) != 1:
        raise ValueError(f'cannot tell the episode ({len(hits)} hits, tags found: {bool(block)})')
    return hits[0]


def edge(fact, ref):
    s, t, rel, text, va, ia = fact
    return {'source_entity_name': s, 'target_entity_name': t, 'relation_type': rel, 'fact': text,
            'valid_at': ref if va == 'REF' else va, 'invalid_at': ia, 'episode_indices': [0]}


def answer(name, prompt):
    if name == 'ExtractedEntities':
        return {'extracted_entities': [{'name': n, 'entity_type_id': 0} for n in current_episode(prompt)[1]]}
    if name == 'ExtractedEdges':
        ref = iso(re.search(r'<REFERENCE_TIME>\s*(.*?)\s*#', prompt, re.S).group(1))
        return {'edges': [edge(current_episode(prompt)[2], ref)]}
    if name == 'CombinedExtraction':
        _, names, fact = current_episode(prompt)
        e = edge(fact, None)
        del e['valid_at'], e['invalid_at']
        return {'extracted_entities': [{'name': n, 'entity_type_id': 0} for n in names], 'edges': [e]}
    if name == 'BatchEdgeTimestamps':
        facts = json.loads(re.search(r'<FACTS>\s*(.*?)\s*</FACTS>', prompt, re.S).group(1))
        return {'timestamps': [{'valid_at': f['reference_time'] if FACT[f['fact']][4] == 'REF' else FACT[f['fact']][4],
                                'invalid_at': FACT[f['fact']][5]} for f in facts]}
    if name == 'EdgeDuplicate':
        def rows(tag):
            return ast.literal_eval(re.search(rf'<{tag}>\s*(.*?)\s*</{tag}>', prompt, re.S).group(1))
        new = re.search(r'<NEW FACT>\s*(.*?)\s*</NEW FACT>', prompt, re.S).group(1)
        hit = [r['idx'] for r in rows('EXISTING FACTS') + rows('FACT INVALIDATION CANDIDATES')
               if {r['fact'], new} in CONTRA]
        CALLS.append(('judge_named', len(hit)))
        return {'duplicate_facts': [], 'contradicted_facts': hit}
    if name == 'SummarizedEntities':
        return {'summaries': []}
    UNEXPECTED.append(name)
    raise ValueError('no script for ' + name)


class Model(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        name = req.get('response_format', {}).get('json_schema', {}).get('name', '?')
        prompt = '\n'.join(m['content'] for m in req['messages'])
        CALLS.append((name, 1))
        PROMPTS.setdefault(name, prompt)
        try:
            content, code = json.dumps(answer(name, prompt)), 200
            body = {'id': 'x', 'object': 'chat.completion', 'created': 0, 'model': 'scripted-model',
                    'choices': [{'index': 0, 'finish_reason': 'stop',
                                 'message': {'role': 'assistant', 'content': content}}]}
        except Exception as e:
            UNEXPECTED.append(f'{name}: {type(e).__name__} {e}')
            code, body = 400, {'error': {'message': str(e)}}
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class Catch(logging.Handler):
    records = []

    def emit(self, r):
        self.records.append((r.levelname, r.name, r.getMessage().split('\n')[0][:200]))


# ---------------- Neo4j, own config and data ----------------
def start_neo4j():
    nd = os.path.join(work, 'neo4j-' + mode)
    shutil.rmtree(nd, ignore_errors=True)  # a fresh store each run
    os.makedirs(nd + '/conf')
    os.makedirs(nd + '/tmp')
    for f in ('user-logs.xml', 'server-logs.xml'):
        shutil.copy(f'{install}/neo4j/conf/{f}', nd + '/conf/' + f)
    conf = [l for l in open(install + '/neo4j/conf/neo4j.conf').read().splitlines()
            if l.startswith('server.jvm.additional')]
    conf += ['server.default_listen_address=127.0.0.1', f'server.bolt.listen_address=127.0.0.1:{BOLT}',
             'server.http.enabled=false', 'server.https.enabled=false', 'dbms.security.auth_enabled=false',
             'dbms.usage_report.enabled=false', 'server.memory.heap.initial_size=512m',
             'server.memory.heap.max_size=512m', 'server.memory.pagecache.size=128m',
             f'server.jvm.additional=-Djava.io.tmpdir={nd}/tmp']
    for key in ('data', 'logs', 'run', 'import', 'plugins', 'transaction.logs.root', 'licenses'):
        d = f'{nd}/{key}'
        os.makedirs(d, exist_ok=True)
        conf.append(f'server.directories.{key}={d}')
    open(nd + '/conf/neo4j.conf', 'w').write('\n'.join(conf) + '\n')
    with socket.socket() as s:
        if s.connect_ex(('127.0.0.1', BOLT)) == 0:
            sys.exit('port busy: not mine, stop')
    env = dict(os.environ, NEO4J_CONF=nd + '/conf', JAVA_HOME=install + '/jre/Contents/Home')
    proc = subprocess.Popen([install + '/neo4j/bin/neo4j', 'console'], env=env, start_new_session=True,
                            stdout=open(nd + '/console.log', 'w'), stderr=subprocess.STDOUT)
    for _ in range(180):
        if 'Started.' in open(nd + '/console.log').read():
            return proc
        if proc.poll() is not None:
            break
        time.sleep(0.5)
    stop(proc)
    sys.exit('neo4j did not start: ' + open(nd + '/console.log').read()[-2000:])


def stop(proc):
    try:
        os.killpg(proc.pid, signal.SIGTERM)  # own process group only
        proc.wait(40)
    except ProcessLookupError:
        pass
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
    print('neo4j stopped, exit', proc.poll())


# ---------------- the cases ----------------
def fmt(d):
    return 'empty' if d is None else d.isoformat().replace('+00:00', 'Z')


async def run(port):
    from graphiti_core import Graphiti
    from graphiti_core.cross_encoder.client import CrossEncoderClient
    from graphiti_core.driver.neo4j_driver import Neo4jDriver
    from graphiti_core.embedder.client import EmbedderClient
    from graphiti_core.llm_client import LLMRuntime, LLMTransport
    from graphiti_core.llm_client.config import LLMConfig
    from graphiti_core.llm_client.openai_generic_client import OpenAIGenericClient
    from graphiti_core.nodes import EpisodeType
    from graphiti_core.search.search_filters import ComparisonOperator as Op, DateFilter, SearchFilters
    from graphiti_core.utils.bulk_utils import RawEpisode

    class Embed(EmbedderClient):  # bag of words, hashed: fixed and deterministic
        def vec(self, text):
            v = [0.0] * 64
            for w in re.findall(r'\w+', str(text).lower()):
                v[int(hashlib.sha256(w.encode()).hexdigest(), 16) % 64] += 1.0
            n = sum(x * x for x in v) ** 0.5 or 1.0
            return [x / n for x in v]

        async def create(self, input_data):
            return self.vec(input_data if isinstance(input_data, str) else list(input_data)[0])

        async def create_batch(self, items):
            return [self.vec(t) for t in items]

    class Rank(CrossEncoderClient):
        async def rank(self, query, passages):
            return [(p, 1.0) for p in passages]

    llm = OpenAIGenericClient(LLMConfig(api_key='not-a-key', base_url=f'http://127.0.0.1:{port}/v1',
                                        model='scripted-model'))
    g = Graphiti(Neo4jDriver(f'bolt://127.0.0.1:{BOLT}', 'neo4j', 'unused'),
                 llm_runtime=LLMRuntime(model=LLMTransport(llm).model('scripted-model')),
                 embedder=Embed(), cross_encoder=Rank())
    await g.build_indices_and_constraints()

    async def add(gid, key, at):
        await g.add_episode(name=key, episode_body=EP[key][0], source=EpisodeType.message,
                            source_description='chat', reference_time=at, group_id=gid)

    async def bulk(gid, items):
        await g.add_episode_bulk(
            [RawEpisode(name=k, content=EP[k][0], source=EpisodeType.message, source_description='chat',
                        reference_time=at) for k, at in items], group_id=gid)

    s, us = timedelta(seconds=1), timedelta(microseconds=1)
    one = lambda k, at: ('one', k, at)
    many = lambda *i: ('bulk', i)
    if mode == 'obs1':
        cases = {'bad_end_before_start': [one('bad', T)], 'control_right_end_future': [one('good', T)],
                 'control_right_end_past': [one('goodpast', T)], 'extra_inverted_in_future': [one('badfuture', T)],
                 'bulk_bad_end_before_start': [many(('bad', T))], 'bulk_control_right_end': [many(('good', T))]}
    elif mode == 'obs2':
        cases = {'same_time': [one('berlin', T), one('paris', T)],
                 'same_time_saved_reversed': [one('paris', T), one('berlin', T)],
                 'same_time_same_pair': [one('engineer', T), one('manager', T)],
                 'same_time_same_pair_reversed': [one('manager', T), one('engineer', T)],
                 'control_plus_1s': [one('berlin', T), one('paris', T + s)],
                 'control_plus_1us': [one('berlin', T), one('paris', T + us)],
                 'control_plus_1s_same_pair': [one('engineer', T), one('manager', T + s)],
                 'older_time_saved_second': [one('paris', T + s), one('berlin', T)],
                 'control_same_time_dates_in_text': [one('berlin_dated', T), one('paris_dated', T)]}
    else:
        cases = {'bulk_both_same_time_diff_target': [many(('berlin', T), ('paris', T))],
                 'bulk_both_plus_1s_diff_target': [many(('berlin', T), ('paris', T + s))],
                 'bulk_both_same_time_same_pair': [many(('engineer', T), ('manager', T))],
                 'bulk_both_plus_1s_same_pair': [many(('engineer', T), ('manager', T + s))],
                 'one_then_bulk_same_time': [one('berlin', T), many(('paris', T))],
                 'one_then_bulk_plus_1s': [one('berlin', T), many(('paris', T + s))]}

    root = logging.getLogger()
    now = datetime.now(UTC)
    true_now = SearchFilters(invalid_at=[[DateFilter(comparison_operator=Op.is_null)],
                                         [DateFilter(date=now, comparison_operator=Op.greater_than)]])
    print('today', fmt(now))
    for case, steps in cases.items():
        for rep in (1, 2, 3):
            gid = f'{case}-{rep}'
            CALLS.clear()
            UNEXPECTED.clear()
            Catch.records.clear()
            error = None
            try:
                for st in steps:
                    await (add(gid, st[1], st[2]) if st[0] == 'one' else bulk(gid, st[1]))
            except Exception as e:
                error = f'{type(e).__name__}: {e}'
            # neo4j.notifications: the database noting property names a new store does not have yet
            warns = [r for r in Catch.records if r[1] != 'neo4j.notifications']
            notes = len(Catch.records) - len(warns)
            calls = {}
            for n, c in CALLS:
                calls[n] = calls.get(n, 0) + c
            edges = sorted(await g.edges.entity.get_by_group_ids([gid]), key=lambda e: (e.created_at, e.fact))
            print(f'\nCASE {case} rep {rep}: error={error} unexpected={UNEXPECTED} model_calls={calls}')
            for r in warns:
                print('  LOG', *r)
            print(f'  warnings_or_errors={len(warns)} (plus neo4j.notifications={notes})')
            for e in edges:
                print(f'  FACT "{e.fact}" valid_at={fmt(e.valid_at)} invalid_at={fmt(e.invalid_at)} '
                      f'expired_at={"empty" if e.expired_at is None else "set"}')
            query = edges[0].fact if edges else 'Alice'
            plain = [e.fact for e in (await g.search(query, group_ids=[gid])).edges]
            filt = [e.fact for e in (await g.search(query, group_ids=[gid], search_filters=true_now)).edges]
            print(f'  SEARCH plain={sorted(plain)}')
            print(f'  SEARCH true_now={sorted(filt)}')
    if mode == 'obs2':
        p = PROMPTS['ExtractedEdges']
        print('\n--- extraction prompt, lines about time ---')
        print('\n'.join(l for l in p.split('\n') if re.search(r'REFERENCE_TIME|valid_at|timestamp|ongoing', l)))
    await g.close()


logging.getLogger().addHandler(Catch(level=logging.WARNING))
server = ThreadingHTTPServer(('127.0.0.1', 0), Model)
threading.Thread(target=server.serve_forever, daemon=True).start()
import graphiti_core
from importlib.metadata import version
print('graphiti-core', version('graphiti-core'), 'mode', mode)
neo = start_neo4j()
try:
    asyncio.run(run(server.server_address[1]))
finally:
    stop(neo)
