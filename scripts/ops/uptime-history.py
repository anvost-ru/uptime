#!/usr/bin/env python3
"""Read the current failure streak and delivered-alert markers from Actions."""
import json
import os
import subprocess
from datetime import datetime


def epoch(value):
    return int(datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp())


def summarize(jobs):
    """Jobs newest first; ignore runs that never executed the probe."""
    state, started, last_alert = 'unknown', 0, 0
    for job in jobs:
        steps = job.get('steps', [])
        probe = next((s for s in steps if s['name'] == 'Probe availability'), {})
        conclusion = probe.get('conclusion')
        if conclusion not in ('success', 'failure'):
            continue
        if conclusion == 'success':
            if state == 'unknown':
                state = 'ok'
            break
        state = 'failed'
        started = epoch(probe['completed_at'])
        marker = next((s for s in steps if s['name'] == 'Outage notification sent'), None)
        # Before throttling was introduced, every failed probe sent an alert.
        if marker is None or marker.get('conclusion') == 'success':
            last_alert = max(last_alert, epoch((marker or probe)['completed_at']))
    return state, started, last_alert


def api(path):
    return json.loads(subprocess.check_output(['gh', 'api', path], text=True))


def history():
    repo, branch, current = os.environ['GH_REPO'], os.environ['RUN_BRANCH'], int(os.environ['RUN_ID'])
    from urllib.parse import urlencode
    page = 1
    while True:
        query = urlencode(dict(branch=branch, status='completed', per_page=100, page=page))
        runs = api(f'repos/{repo}/actions/workflows/external-uptime.yml/runs?{query}')['workflow_runs']
        if not runs:
            return
        for run in runs:
            if run['id'] == current or run['conclusion'] not in ('success', 'failure'):
                continue
            jobs = api(f'repos/{repo}/actions/runs/{run["id"]}/jobs?filter=latest&per_page=100')['jobs']
            for job in jobs:
                yield job
                if any(s['name'] == 'Probe availability' and s['conclusion'] == 'success'
                       for s in job.get('steps', [])):
                    return
        page += 1


if __name__ == '__main__':
    state, started, last_alert = summarize(history())
    with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
        output.write(f'state={state}\nstreak_started_at={started}\nlast_alert_at={last_alert}\n')
