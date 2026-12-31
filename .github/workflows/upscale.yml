name: RelayVSR Video Upscaler

on:
  workflow_dispatch:
    inputs:
      jobs_url:
        description: "Cloudinary upscale jobs JSON URL"
        required: true
        type: string
      run_id:
        description: "Run ID"
        required: true
        type: string
      retry_round:
        description: "Retry round"
        required: false
        default: "0"
        type: string

jobs:
  setup:
    runs-on: ubuntu-latest
    timeout-minutes: 5
    outputs:
      matrix: ${{ steps.calc.outputs.matrix }}
    steps:
      - uses: actions/checkout@v4

      - uses: actions/setup-python@v5
        with:
          python-version: '3.10'

      - name: Install cloudinary & requests
        run: pip install -q cloudinary requests

      - name: Calculate Jobs Automatically (250 per chunk)
        id: calc
        env:
          JOBS_URL: ${{ inputs.jobs_url }}
          RUN_ID: ${{ inputs.run_id }}
          RETRY_ROUND: ${{ inputs.retry_round }}
          CLOUDINARY_CLOUD_NAME: ${{ secrets.CLOUDINARY_CLOUD_NAME }}
          CLOUDINARY_API_KEY: ${{ secrets.CLOUDINARY_API_KEY }}
          CLOUDINARY_API_SECRET: ${{ secrets.CLOUDINARY_API_SECRET }}
          GH_PAT: ${{ secrets.GH_PAT }}
          GITHUB_REPOSITORY: ${{ github.repository }}
        run: |
          python3 << 'PYEOF'
          import json, math, os, time, urllib.request, cloudinary, cloudinary.uploader, requests

          VIDEOS_PER_JOB = 1
          MAX_JOBS_PER_RUN = 250

          url = os.environ["JOBS_URL"]
          req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
          with urllib.request.urlopen(req, timeout=60) as resp:
              data = json.loads(resp.read().decode("utf-8"))

          total_jobs_input = len(data)
          chunk = data[:MAX_JOBS_PER_RUN]
          remaining = data[MAX_JOBS_PER_RUN:]

          total_jobs = max(1, math.ceil(len(chunk) / VIDEOS_PER_JOB))
          machines = list(range(1, total_jobs + 1))

          retry_round = os.environ.get("RETRY_ROUND", "0")
          print(f"Round {retry_round} | Total Jobs: {total_jobs_input} | This chunk: {len(chunk)} | Next chunk remaining: {len(remaining)}")

          if remaining:
              run_id = os.environ["RUN_ID"]
              cloudinary.config(
                  cloud_name=os.environ["CLOUDINARY_CLOUD_NAME"],
                  api_key=os.environ["CLOUDINARY_API_KEY"],
                  api_secret=os.environ["CLOUDINARY_API_SECRET"],
                  secure=True,
              )
              res = cloudinary.uploader.upload(
                  json.dumps(remaining, ensure_ascii=False).encode("utf-8"),
                  resource_type="raw",
                  public_id=f"upscale_jobs/{run_id}_chunk_{int(time.time())}",
                  overwrite=True,
              )
              next_url = res["secure_url"]
              print("☁️ Next chunk URL:", next_url)

              token = os.environ.get("GH_PAT", "").strip()
              if token:
                  repo = os.environ["GITHUB_REPOSITORY"]
                  api = f"https://api.github.com/repos/{repo}/actions/workflows/upscale.yml/dispatches"
                  headers = {
                      "Authorization": f"Bearer {token}",
                      "Accept": "application/vnd.github+json",
                      "X-GitHub-Api-Version": "2022-11-28",
                  }
                  payload = {
                      "ref": "main",
                      "inputs": {
                          "jobs_url": next_url,
                          "run_id": run_id,
                          "retry_round": str(retry_round),
                      },
                  }
                  r = requests.post(api, headers=headers, json=payload, timeout=60)
                  print(f"🚀 Next chunk trigger response: {r.status_code} | {r.text[:200]}")
              else:
                  print("⚠️ GH_PAT missing — next chunk trigger nahi hua")

          with open(os.environ["GITHUB_OUTPUT"], "a") as out:
              out.write(f"matrix={json.dumps(machines)}\n")
          PYEOF

  upscale:
    needs: setup
    runs-on: ubuntu-latest
    timeout-minutes: 5          # 🔥 पूरा job max 5 minute
    strategy:
      fail-fast: false
      max-parallel: 2
      matrix:
        machine_id: ${{ fromJson(needs.setup.outputs.matrix) }}

    steps:
      - uses: actions/checkout@v4

      - uses: actions/setup-python@v5
        with:
          python-version: '3.10'

      - name: Install dependencies
        run: |
          sudo apt-get update -qq -o Acquire::http::Timeout=20 -o Acquire::https::Timeout=20 -o Acquire::Retries=1
          sudo apt-get install -y -qq ffmpeg
          pip install gradio_client requests cloudinary

      - name: Upscale videos
        env:
          CLOUDINARY_CLOUD_NAME: ${{ secrets.CLOUDINARY_CLOUD_NAME }}
          CLOUDINARY_API_KEY: ${{ secrets.CLOUDINARY_API_KEY }}
          CLOUDINARY_API_SECRET: ${{ secrets.CLOUDINARY_API_SECRET }}
          JOBS_URL: ${{ inputs.jobs_url }}
          RUN_ID: ${{ inputs.run_id }}
          RETRY_ROUND: ${{ inputs.retry_round }}
        run: python upscale_videos.py ${{ matrix.machine_id }}

  collect_and_retry:
    needs: upscale
    if: always()               # 🔥 upscale timeout/fail ho tab bhi chalega
    runs-on: ubuntu-latest
    timeout-minutes: 5
    steps:
      - uses: actions/checkout@v4

      - uses: actions/setup-python@v5
        with:
          python-version: '3.10'

      - name: Install dependencies
        run: pip install requests cloudinary

      - name: Merge missing/failed jobs from Cloudinary and trigger next round
        env:
          CLOUDINARY_CLOUD_NAME: ${{ secrets.CLOUDINARY_CLOUD_NAME }}
          CLOUDINARY_API_KEY: ${{ secrets.CLOUDINARY_API_KEY }}
          CLOUDINARY_API_SECRET: ${{ secrets.CLOUDINARY_API_SECRET }}
          JOBS_URL: ${{ inputs.jobs_url }}
          RUN_ID: ${{ inputs.run_id }}
          RETRY_ROUND: ${{ inputs.retry_round }}
          GH_PAT: ${{ secrets.GH_PAT }}
          GITHUB_REPOSITORY: ${{ github.repository }}
        run: |
          python3 << 'PYEOF'
          import os, json, urllib.request, cloudinary, cloudinary.api, cloudinary.uploader, requests

          cloudinary.config(
              cloud_name=os.environ["CLOUDINARY_CLOUD_NAME"],
              api_key=os.environ["CLOUDINARY_API_KEY"],
              api_secret=os.environ["CLOUDINARY_API_SECRET"],
              secure=True,
          )

          run_id = os.environ["RUN_ID"]
          retry_round = os.environ.get("RETRY_ROUND", "0")
          jobs_url = os.environ["JOBS_URL"]

          # 1. Original jobs load karo
          req = urllib.request.Request(jobs_url, headers={"User-Agent": "Mozilla/5.0"})
          with urllib.request.urlopen(req, timeout=60) as resp:
              all_jobs = json.loads(resp.read().decode("utf-8"))

          MAX_JOBS_PER_RUN = 250
          chunk = all_jobs[:MAX_JOBS_PER_RUN]

          # 2. Cloudinary pe already upscaled clips dekho
          res = cloudinary.api.resources(
              resource_type="video",
              type="upload",
              prefix=f"upscaled_clips/{run_id}/",
              max_results=500,
          )
          done_ids = set()
          for item in res.get("resources", []):
              fname = item["public_id"].split("/")[-1]
              if fname.startswith("video_"):
                  done_ids.add(fname.replace("video_", ""))

          print(f"☁️ Already upscaled in Cloudinary: {len(done_ids)} clips")

          # 3. Jo missing hain (timeout/fail/cancel) unhe collect karo
          merged = []
          seen = set()
          for job in chunk:
              bid = job.get("block_id") if isinstance(job, dict) else str(job)
              if bid and bid not in done_ids and bid not in seen:
                  seen.add(bid)
                  merged.append(job)

          # 4. Agar failed_jobs.json bhi upload hua tha to merge karo
          res_f = cloudinary.api.resources(
              resource_type="raw",
              type="upload",
              prefix=f"upscale_failed/{run_id}_",
              max_results=500,
          )
          suffix = f"_round_{retry_round}"
          for item in res_f.get("resources", []):
              if not item["public_id"].endswith(suffix):
                  continue
              try:
                  data = json.loads(requests.get(item["secure_url"], timeout=30).text)
                  for job in data:
                      bid = job.get("block_id") if isinstance(job, dict) else str(job)
                      if bid and bid not in done_ids and bid not in seen:
                          seen.add(bid)
                          merged.append(job)
              except Exception as e:
                  print("Skip", item["public_id"], e)

          missing_ids = [j.get("block_id") for j in merged if isinstance(j, dict)]
          print(f"🔎 Missing/failed jobs for retry: {len(merged)} -> {missing_ids}")

          if not merged:
              print("🎉 Sab upscale ho gaye!")
              raise SystemExit(0)

          round_now = int(retry_round)
          if round_now >= 15:
              print("⚠️ Max 15 retry rounds reached")
              raise SystemExit(0)

          next_round = round_now + 1

          up_res = cloudinary.uploader.upload(
              json.dumps(merged, ensure_ascii=False).encode("utf-8"),
              resource_type="raw",
              public_id=f"upscale_jobs/{run_id}_retry_{next_round}",
              overwrite=True,
          )
          retry_url = up_res["secure_url"]
          print("☁️ Retry jobs URL:", retry_url)

          token = os.environ.get("GH_PAT", "").strip()
          if not token:
              print("❌ GH_PAT missing")
              raise SystemExit(1)

          repo = os.environ["GITHUB_REPOSITORY"]
          api = f"https://api.github.com/repos/{repo}/actions/workflows/upscale.yml/dispatches"
          headers = {
              "Authorization": f"Bearer {token}",
              "Accept": "application/vnd.github+json",
              "X-GitHub-Api-Version": "2022-11-28",
          }
          payload = {
              "ref": "main",
              "inputs": {
                  "jobs_url": retry_url,
                  "run_id": run_id,
                  "retry_round": str(next_round),
              },
          }
          r = requests.post(api, headers=headers, json=payload, timeout=60)
          print(f"🚀 Next round trigger: {r.status_code} | {r.text[:200]}")
          if r.status_code not in (200, 204):
              raise SystemExit(1)
          print(f"✅ Round {next_round} triggered with {len(merged)} failed jobs")
          PYEOF
