# Deploying Zuhoor

Two Render services run this app, and **both** have to be deployed. Deploying
the web service alone leaves the scans on old code, because the scan runner is
the worker.

| Service | Render service | What it runs |
| --- | --- | --- |
| `seo-agent` | `srv-dc7ibhe7bikc73fr8km0` | the web app: pages, API, `/version` |
| `seo-agent-worker` | `srv-dcc61j6i0phs738hkjr0` | `CRAWL_RUNNER=worker`: the crawl + audit loop |

Measured 2026-12-10: the audit fixes of that day (8ca64d1, e77f836) were live on
the web service for two hours while every scan still ran the old code on the
worker. A `/version` check on the web says nothing about the worker.

## Steps

1. Push to `main` on `github.com/infogetdealora-lgtm/seo-agent`.
2. Auto-Deploy is **off** on both services. Deploy each one by hand:
   - Render dashboard -> the service -> **Deploys** -> **Manual Deploy** ->
     **Deploy latest commit**.
   - Web: <https://dashboard.render.com/web/srv-dc7ibhe7bikc73fr8km0/deploys>
   - Worker: <https://dashboard.render.com/web/srv-dcc61j6i0phs738hkjr0/deploys>
3. Wait for **Live** on each deploy page, then verify the commit on both:
   - Web: `GET https://seo-agent-yq46.onrender.com/version?cb=<any>` returns
     `{"commit":"<sha7>"}`.
   - Worker: its Deploys page shows `Live <sha7>` for the newest deploy.
4. A worker restart kills the scan it was running and leaves the run row
   `running`. The watchdog closes it as `__interrupted__` after its quiet
   window, and only then does a new scan start. Do not start a scan in the
   middle of a worker deploy.

## Rule for reports

Any number about a scan, an audit or its duration is quoted together with the
live commit of **both** services. A number with only the web commit is not a
measurement of the code that ran.
