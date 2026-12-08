"""Run-board routes: an aggregated overview, per-board detail and board-scoped lifecycle operations."""
from .runs_service import OPERATIONS


def route_runs(handler, path):
    from .http_server import RequestError
    runs = getattr(handler.server, 'runs', None)
    if runs is None:
        raise RequestError(404, 'Run boards are not enabled')
    parts = path.strip('/').split('/')
    if handler.command == 'GET':
        if parts == ['api', 'runs']:
            return handler._send(200, runs.overview())
        if parts == ['api', 'runs', 'factory', 'health']:
            return handler._send(200, runs.factory_health())
        if len(parts) == 3 and parts[:2] == ['api', 'runs']:
            return handler._send(200, runs.board(parts[2]))
        if len(parts) == 4 and parts[:2] == ['api', 'runs'] and parts[3] == 'mockup':
            data, kind = runs.mockup(parts[2])
            return handler._send(200, data, kind)
    elif handler.command == 'POST' and parts == ['api', 'runs', 'factory', 'improvements']:
        body = handler._body()  # same local-origin and token protection as every other mutation
        if set(body) - {'key', 'status', 'note'} or not isinstance(body.get('note', ''), str):
            raise RequestError(400, 'An improvement decision takes only key, status and note')
        return handler._send(200, runs.mark_improvement(body.get('key'), body.get('status'), body.get('note', '')))
    elif handler.command == 'POST' and len(parts) == 4 and parts[:2] == ['api', 'runs'] and parts[3] == 'recover':
        body = handler._body()  # same local-origin and token protection as every other mutation
        if set(body) - {'action', 'note', 'task', 'count'}:
            raise RequestError(400, 'A recovery takes only action, note, task and count')
        return handler._send(200, runs.recover(parts[2], body))
    elif handler.command == 'POST' and len(parts) == 4 and parts[:2] == ['api', 'runs'] and parts[3] == 'archive-cards':
        body = handler._body()
        if set(body) - {'cards'}:
            raise RequestError(400, 'Only a list of cards may be archived')
        return handler._send(200, runs.archive_cards(parts[2], body.get('cards')))
    elif handler.command == 'POST' and len(parts) == 4 and parts[:2] == ['api', 'runs'] and parts[3] in OPERATIONS:
        body = handler._body()  # same local-origin and token protection as every other mutation
        if set(body) - {'reason'}:
            raise RequestError(400, 'Only a reason may accompany a run operation')
        reason = body.get('reason', '')
        if not isinstance(reason, str):
            raise RequestError(400, 'Reason must be text')
        return handler._send(200, runs.operate(parts[2], parts[3], reason))
    raise RequestError(404, 'Run route not found')
