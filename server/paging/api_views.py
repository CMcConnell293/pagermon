"""HTTP API (contracts C1-C4). Response shapes follow the legacy API.

The views are csrf_exempt because API-key clients send no cookies.
Session requests still get a CSRF check (api_auth.csrf_failure).
"""

import json
import logging

from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from paging import (alias_source, api_auth, capcodes_csv, ingest, queries,
                    settings_store)
from paging.models import Capcode

log = logging.getLogger(__name__)


def _body(request):
    """Return the request body as a dict (JSON or form-encoded)."""
    if request.content_type == 'application/json':
        try:
            data = json.loads(request.body.decode('utf-8') or '{}')
        except (UnicodeDecodeError, ValueError):
            return None
        return data if isinstance(data, dict) else None
    return request.POST.dict()


def _read_gate(request):
    """Return (viewer, error_response). apiSecurity closes reads."""
    viewer = api_auth.get_viewer(request)
    if settings_store.get('messages.apiSecurity') and \
            not viewer.may_read_secure:
        return viewer, api_auth.unauthorized()
    return viewer, None


def _admin_gate(request):
    viewer = api_auth.get_viewer(request)
    if not viewer.may_admin:
        return viewer, api_auth.unauthorized()
    return viewer, api_auth.csrf_failure(request, viewer)


def _since_id(request):
    """Additive polling parameter; invalid values are ignored."""
    raw = request.GET.get('since_id')
    if raw is not None and raw.strip().isdigit():
        return int(raw)
    return None


def _page_args(request):
    settings = settings_store.get_all()
    return (queries.parse_page(request.GET.get('page')),
            queries.parse_limit(request.GET.get('limit'), settings))


# -- messages --------------------------------------------------------------

@csrf_exempt
@require_http_methods(['GET', 'POST'])
def messages(request):
    if request.method == 'POST':
        return _post_message(request)
    viewer, error = _read_gate(request)
    if error:
        return error
    page, limit = _page_args(request)
    since_id = _since_id(request)
    if since_id is not None:
        page = 0
    return JsonResponse(queries.list_messages(viewer, page, limit,
                                              since_id=since_id))


def _post_message(request):
    viewer = api_auth.get_viewer(request)
    if not viewer.may_ingest:
        return api_auth.unauthorized()
    error = api_auth.csrf_failure(request, viewer)
    if error:
        return error
    payload = _body(request)
    if payload is None:
        return JsonResponse({'message': 'Error - invalid request body'},
                            status=400)
    try:
        result = ingest.ingest(payload)
    except ingest.IngestError as err:
        # Legacy answered 500 for a missing field; clients may retry on it.
        return JsonResponse({'message': str(err)}, status=500)
    return HttpResponse(str(result))


@csrf_exempt
@require_http_methods(['GET'])
def message_detail(request, message_id):
    viewer, error = _read_gate(request)
    if error:
        return error
    return JsonResponse(queries.get_message(viewer, message_id), safe=False)


@csrf_exempt
@require_http_methods(['GET'])
def message_search(request):
    viewer, error = _read_gate(request)
    if error:
        return error
    page, limit = _page_args(request)
    since_id = _since_id(request)
    if since_id is not None:
        page = 0
    get = request.GET
    return JsonResponse(queries.search_messages(
        viewer, page, limit, q=get.get('q', ''), agency=get.get('agency', ''),
        address=get.get('address', ''), alias=get.get('alias', ''),
        since_id=since_id))


# -- capcodes (admin API used by import.js and contracts C3/C4) -------------

def _flag(value):
    return str(value).strip().lower() in ('1', 'true')


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def capcodes(request):
    viewer, error = _admin_gate(request)
    if error:
        return error
    if request.method == 'GET':
        return JsonResponse([capcodes_csv.as_dict(c)
                             for c in capcodes_csv.sorted_capcodes()],
                            safe=False)
    body = _body(request)
    if not body or not body.get('address') or not body.get('alias'):
        return JsonResponse({'message': 'Error - address or alias missing'},
                            status=500)
    pluginconf = body.get('pluginconf') or {}
    if isinstance(pluginconf, str):
        try:
            pluginconf = json.loads(pluginconf)
        except ValueError:
            pluginconf = None
    if not isinstance(pluginconf, dict):
        return JsonResponse({'message': 'Error - pluginconf must be an '
                                        'object'}, status=400)
    fields = {
        'address': str(body['address'])[:255],
        'alias': str(body['alias']),
        'agency': body.get('agency') or None,
        'icon': body.get('icon') or 'question',
        'color': body.get('color') or 'black',
        'ignore': _flag(body.get('ignore', 0)),
        'pluginconf': pluginconf,
    }
    capcode_id = body.get('id')
    if capcode_id in (None, '', 'new'):
        capcode = Capcode.objects.create(**fields)
    elif not str(capcode_id).isdigit():
        return JsonResponse({'message': 'Error - invalid id'}, status=400)
    else:
        with transaction.atomic():
            capcode = Capcode.objects.filter(pk=capcode_id).first()
            if capcode is None:
                return JsonResponse({'message': 'Capcode not found'},
                                    status=404)
            if capcode.from_source and any(
                    getattr(capcode, name) != fields[name]
                    for name in ('address',) + alias_source.FIELDS):
                return JsonResponse(
                    {'message': 'Error - the alias source controls this '
                                'alias; change it at the source'},
                    status=409)
            if capcode.address != fields['address']:
                fields['source_data'] = None
            Capcode.objects.filter(pk=capcode_id).update(**fields)
    alias_source.aliases_changed()
    return HttpResponse(str(capcode.id))


@csrf_exempt
@require_http_methods(['GET'])
def alias_feed(request):
    """The alias list for servers that use this server as their alias
    source (D28). Not in legacy."""
    viewer = api_auth.get_viewer(request)
    if not viewer.may_read_aliases:
        return api_auth.unauthorized()
    body, etag = alias_source.feed()
    if request.headers.get('If-None-Match') == etag:
        response = HttpResponse(status=304)
    else:
        response = HttpResponse(body, content_type='application/json')
    response['ETag'] = etag
    response['Cache-Control'] = 'private, no-cache'
    return response


@csrf_exempt
@require_http_methods(['POST'])
def capcode_refresh(request):
    viewer, error = _admin_gate(request)
    if error:
        return error
    changed = queries.refresh_aliases()
    settings_store.set_value('aliases.refreshRequired', False)
    log.info('Alias refresh: %d messages changed', changed)
    return JsonResponse({'status': 'ok'})


@csrf_exempt
@require_http_methods(['POST'])
def capcode_export(request):
    viewer, error = _admin_gate(request)
    if error:
        return error
    return JsonResponse({'status': 'ok', 'data': capcodes_csv.export_csv()})
