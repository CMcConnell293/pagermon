"""Concurrency check: many identical pages at the same time.

Two receivers often decode the same page and POST it at the same
moment. With duplicate filtering on, exactly one copy must be stored.

Usage:
    python3 -m contract.concurrency --adapter django \
        --python /path/to/venv/bin/python [--requests 20] [--rounds 5]
    python3 -m contract.concurrency --adapter legacy --legacy-dir DIR
"""

import argparse
import sys
import threading

from contract.runner import Client, build_adapter


def one_round(adapter, round_no, count):
    barrier = threading.Barrier(count)
    results = [None] * count
    payload = {'address': '1234567', 'message': 'Concurrent page %d'
               % round_no, 'datetime': 1700000000 + round_no,
               'source': 'RX%d' % round_no}

    def worker(index):
        client = Client(adapter.base_url, timeout=60)
        barrier.wait()
        resp = client.request('POST', '/api/messages',
                              headers={'apikey': adapter.api_key},
                              form=payload)
        results[index] = (resp.status, resp.text)

    threads = [threading.Thread(target=worker, args=(i,))
               for i in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    stored = [text for status, text in results
              if status == 200 and text.isdigit()]
    dupes = [text for status, text in results
             if status == 200 and text == 'Ignoring duplicate']
    errors = [r for r in results if r[0] != 200]
    return stored, dupes, errors


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--adapter', choices=['legacy', 'django'],
                        default='django')
    parser.add_argument('--legacy-dir')
    parser.add_argument('--server-dir', default='server')
    parser.add_argument('--python')
    parser.add_argument('--port', type=int, default=3997)
    parser.add_argument('--requests', type=int, default=20)
    parser.add_argument('--rounds', type=int, default=5)
    args = parser.parse_args(argv)

    adapter = build_adapter(args)
    failed = False
    try:
        adapter.reset()
        for round_no in range(args.rounds):
            stored, dupes, errors = one_round(adapter, round_no,
                                              args.requests)
            ok = len(stored) == 1 and not errors
            failed = failed or not ok
            print('round %d: stored=%d duplicates=%d errors=%d %s'
                  % (round_no, len(stored), len(dupes), len(errors),
                     'OK' if ok else 'FAIL %r' % (errors[:3],)))
    finally:
        adapter.cleanup()
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
