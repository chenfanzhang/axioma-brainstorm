"""One prompt to a specific Claude Code session. No auto-selection of recent chats."""
import json
import os
import re
import signal
import subprocess
import time
import uuid


_BASE = ['-p', '--output-format', 'stream-json', '--verbose', '--tools', '', '--safe-mode',
         '--strict-mcp-config', '--disable-slash-commands', '--permission-mode', 'dontAsk',
         '--permission-prompts', 'none']
_ALIASES = ('opus', 'sonnet', 'haiku', 'fable')
_MODEL = re.compile(r'claude-[a-z0-9][a-z0-9.-]{0,92}')


def _env():
    return {k: os.environ[k] for k in ('HOME', 'PATH', 'USER', 'TMPDIR', 'LANG', 'CLAUDE_CONFIG_DIR')
            if k in os.environ}


def _valid(value):
    return (isinstance(value, str) and len(value) < 110
            and (value.removesuffix('[1m]') in _ALIASES
                 or bool(_MODEL.fullmatch(value.removesuffix('[1m]')))))


def _label(value):
    # Never expose free-form metadata (account, agent names, paths or settings).
    ident = value.removesuffix('[1m]')
    match = re.fullmatch(r'claude-(opus|sonnet|haiku|fable)-(\d+)(?:-(\d{1,2}))?', ident)
    if match:
        return match[1].title() + ' ' + match[2] + ('.' + match[3] if match[3] else '')
    return ident.title() if ident in _ALIASES else ident


def catalog(executable, cwd, timeout=15):
    """Claude Agent SDK initialization only. No user message or existing session."""
    uid = str(uuid.uuid4())
    init = {'type': 'control_request', 'request_id': uid,
            'request': {'subtype': 'initialize', 'hooks': {}}}
    try:
        result = subprocess.run(
            [executable, *_BASE, '--input-format', 'stream-json', '--no-session-persistence'],
            input=(json.dumps(init) + '\n').encode(), cwd=cwd, env=_env(), timeout=timeout,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True)
        for line in result.stdout.splitlines():
            if not line.strip():
                continue
            frame = json.loads(line)
            if frame.get('type') != 'control_response':
                continue
            response = frame['response']
            if response.get('request_id') != uid or response.get('subtype') != 'success':
                continue
            models = response['response']['models']
            options, default = {}, ''
            for row in models:
                value, resolved = row.get('value'), row.get('resolvedModel')
                # Pin the advertised version. Never offer dynamic multi-model modes.
                if value != 'default' and not _valid(value):
                    continue
                mid = resolved if _valid(resolved) else value
                if not _valid(mid):
                    continue
                if value == 'default':
                    default = mid
                options[mid] = {'id': mid, 'label': _label(mid)}
            if options:
                return {'options': list(options.values()), 'default': default}
            break
    except (AttributeError, KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError):
        pass
    raise RuntimeError('Could not list models. Check your Claude Code version and sign-in.')


def _matches(choice, actual):
    want = choice.removesuffix('[1m]')
    got = actual.removesuffix('[1m]')
    if want in _ALIASES:
        return got == want or got.startswith('claude-' + want + '-')
    return got == want or bool(re.fullmatch(re.escape(want) + r'-\d{8}', got))


def _identify(data, assistant, configured, requested):
    # modelUsage may include light background calls. Only a main assistant
    # message can disambiguate that aggregate. Never guess by cost or ordering.
    usage = data.get('modelUsage')
    models = set(usage) if isinstance(usage, dict) else set()
    actual = assistant
    if not actual and len(models) == 1:
        actual = next(iter(models))
    if requested and actual and not _valid(actual):
        raise RuntimeError('Claude returned an unverifiable model ID. Reply withheld.')
    if actual and _valid(actual):
        if requested and not _matches(requested, actual):
            raise RuntimeError('Claude used a different model. Reply withheld.')
        if actual in models and _MODEL.fullmatch(actual):
            return actual, 'reported'
    if requested and models and not any(_valid(m) and _matches(requested, m) for m in models):
        raise RuntimeError('Claude usage does not match the selected model. Reply withheld.')
    # No direct evidence of the serving model. An init frame can still
    # confirm the CLI setting. Do not present a requested flag as a receipt.
    if _valid(configured) and (not requested or _matches(requested, configured)):
        return configured, 'configured'
    if requested:
        raise RuntimeError('Claude did not confirm the selected model. Reply withheld.')
    return None


def _parse(output):
    configured = assistant = data = None
    for line in output.splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        kind = item.get('type')
        if kind == 'system' and item.get('subtype') == 'init':
            configured = item.get('model')
        elif kind == 'assistant' and not item.get('parent_tool_use_id'):
            assistant = item.get('message', {}).get('model')
        elif kind == 'result' or (kind is None and 'result' in item):
            if data is not None:
                raise ValueError
            data = item
    return data, assistant, configured


def _supports_name(executable, cwd, timeout):
    # Probe the installed print-mode CLI without a prompt. Never retry a real
    # turn to recover from an unsupported flag.
    try:
        result = subprocess.run([executable, '-p', '--help'], cwd=cwd, env=_env(),
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=min(2, timeout))
        return result.returncode == 0 and b'--name <name>' in result.stdout
    except (OSError, subprocess.SubprocessError):
        return False


def reply(executable, cwd, prompt, session_id=None, source_id=None, timeout=180, cancel=None,
          model=None, report=None, session_name=None):
    if source_id is not None and session_id is not None:
        raise RuntimeError('Specify only one Claude session.')
    argv = [executable, *_BASE]
    if model not in (None, ''):
        if not _valid(model):
            raise RuntimeError('Invalid Claude model ID.')
        argv += ['--model', model]
    target = session_id if session_id is not None else source_id
    if target is not None:
        try:
            target = str(uuid.UUID(target))
        except (TypeError, AttributeError, ValueError):
            raise RuntimeError('Invalid Claude session ID.') from None
        argv += ['--resume', target]
        if source_id is not None:
            argv.append('--fork-session')
    elif (isinstance(session_name, str) and re.fullmatch(r'Brainstorm-[0-9]{3,19}', session_name)
          and not (cancel and cancel.is_set()) and timeout > 0):
        # Process arguments may be visible locally. Never put a topic title in
        # them and never rename an existing or fork-source conversation.
        end = time.monotonic() + timeout
        if _supports_name(executable, cwd, timeout):
            argv += ['--name', session_name]
        timeout = end - time.monotonic()
        if timeout <= 0:
            raise RuntimeError('Claude timed out. Check your sign-in and session.')
    if cancel and cancel.is_set():
        raise RuntimeError('Claude request cancelled.')
    process = subprocess.Popen(argv, cwd=cwd, env=_env(), start_new_session=True, stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    end = time.monotonic() + timeout
    payload = prompt.encode('utf-8')
    try:
        while True:
            if cancel and cancel.is_set():
                raise RuntimeError('Claude request cancelled.')
            if time.monotonic() >= end:
                raise RuntimeError('Claude timed out. Check your sign-in and session.')
            try:
                output, _ = process.communicate(payload, timeout=0.35)
                break
            except subprocess.TimeoutExpired:
                payload = None
    finally:
        if process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
        process.stdin.close()
        process.stdout.close()
    if process.returncode:
        raise RuntimeError('Claude Code failed. Check your sign-in, model access, and session.')
    try:
        data, assistant, configured = _parse(output)
        sid = str(uuid.UUID(data['session_id']))
        text = data['result'].strip()
    except (AttributeError, TypeError, ValueError, KeyError):
        raise RuntimeError('Claude returned an invalid session or reply.') from None
    if data.get('is_error') or data.get('subtype') != 'success' or not text:
        raise RuntimeError('Claude did not complete this turn.')
    if (source_id is not None and target == sid) or (session_id is not None and target != sid):
        raise RuntimeError('Claude session mismatch. Reply withheld.')
    evidence = _identify(data, assistant, configured, model)
    if report is not None and evidence:
        report(*evidence)
    return sid, text
