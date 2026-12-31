import os, sys, json, time, math, shutil, subprocess, requests
import cloudinary, cloudinary.uploader
from gradio_client import Client, handle_file
from gradio_client.exceptions import AppError

# ---------- ENV ----------
CLOUDINARY_CLOUD_NAME = os.environ.get("CLOUDINARY_CLOUD_NAME", "")
CLOUDINARY_API_KEY = os.environ.get("CLOUDINARY_API_KEY", "")
CLOUDINARY_API_SECRET = os.environ.get("CLOUDINARY_API_SECRET", "")
JOBS_URL = os.environ.get("JOBS_URL", "").strip()
RUN_ID = os.environ.get("RUN_ID", "run_unknown")
RETRY_ROUND = os.environ.get("RETRY_ROUND", "0").strip()

cloudinary.config(
    cloud_name=CLOUDINARY_CLOUD_NAME,
    api_key=CLOUDINARY_API_KEY,
    api_secret=CLOUDINARY_API_SECRET,
    secure=True,
)

# ---------- CONFIG ----------
SPACE_ID = "Upsampler/relayvsr"
SAVE_DIR = "upscaled_videos"
INPUT_DIR = "input_videos"
FAILED_FILE = "failed_jobs.json"

VIDEOS_PER_JOB = 1
MAX_RETRIES = 5
WAIT_SECONDS = 15
SCALE = "4x"   # FIXED 4X (bina HF token)

for d in [SAVE_DIR, INPUT_DIR]:
    os.makedirs(d, exist_ok=True)


def load_jobs():
    if JOBS_URL:
        print(f"⬇️ Jobs download: {JOBS_URL}")
        r = requests.get(JOBS_URL, timeout=60)
        r.raise_for_status()
        data = r.json()
        print(f"✅ {len(data)} jobs mile")
        return data
    if os.path.exists("jobs.json"):
        return json.load(open("jobs.json", "r", encoding="utf-8"))
    print("❌ jobs_url / jobs.json nahi mila!")
    return []


JOBS = load_jobs()


def make_client():
    for attempt in range(1, 4):
        try:
            return Client(SPACE_ID)   # No HF token (anonymous)
        except Exception as e:
            print(f"❌ Client error try {attempt}/3: {str(e)[:120]}")
            time.sleep(10)
    raise RuntimeError("RelayVSR client banane me fail")


def download_video(url, path):
    r = requests.get(url, stream=True, timeout=120)
    r.raise_for_status()
    with open(path, "wb") as f:
        for chunk in r.iter_content(8192):
            f.write(chunk)
    return path


def get_video_dims(path):
    try:
        r = subprocess.run(
            f'ffprobe -v error -select_streams v:0 -show_entries stream=width,height -of csv=p=0 "{path}"',
            shell=True, capture_output=True, text=True
        )
        out = r.stdout.strip().split(",")
        if len(out) >= 2:
            return int(out[0]), int(out[1])
    except Exception:
        pass
    return None, None


def prep_input_for_4k_cap(local_in, block_id):
    """
    4K UHD cap safety:
    1024x576 * 4x = 4096x2304 (4K cap se bahar) -> input ko 960x540 karke 4x = 3840x2160.
    """
    w, h = get_video_dims(local_in)
    if not w or not h:
        return local_in

    out_w, out_h = w * 4, h * 4
    MAX_W, MAX_H = 3840, 2160
    MAX_PIXELS = MAX_W * MAX_H

    if out_w <= MAX_W and out_h <= MAX_H and (out_w * out_h) <= MAX_PIXELS:
        return local_in

    scale_factor = min(MAX_W / out_w, MAX_H / out_h)
    new_w = max(2, int(w * scale_factor) // 2 * 2)
    new_h = max(2, int(h * scale_factor) // 2 * 2)

    adjusted = os.path.join(INPUT_DIR, f"{block_id}_4k_fit.mp4")
    print(f"   📐 4x output {out_w}x{out_h} > 4K cap — input ko {new_w}x{new_h} karke 4x karenge")
    cmd = [
        "ffmpeg", "-y", "-i", local_in,
        "-vf", f"scale={new_w}:{new_h}",
        "-c:v", "libx264", "-preset", "fast", "-crf", "18",
        "-c:a", "aac", "-b:a", "128k",
        adjusted
    ]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode == 0 and os.path.exists(adjusted):
        return adjusted
    print(f"   ⚠️ Downscale fail — original input use karenge: {r.stderr[-200:]}")
    return local_in


def upload_to_cloudinary(local_path, block_id):
    public_id = f"upscaled_clips/{RUN_ID}/video_{block_id}"
    res = cloudinary.uploader.upload(
        local_path,
        resource_type="video",
        public_id=public_id,
        overwrite=True,
    )
    return res["secure_url"]


def upload_failed_to_cloudinary(failed_list, machine_id):
    if not failed_list:
        return
    public_id = f"upscale_failed/{RUN_ID}_machine_{machine_id}_round_{RETRY_ROUND}"
    try:
        cloudinary.uploader.upload(
            json.dumps(failed_list, ensure_ascii=False).encode("utf-8"),
            resource_type="raw",
            public_id=public_id,
            overwrite=True,
        )
        print(f"☁️ Failed jobs uploaded to Cloudinary: {public_id}")
    except Exception as ce:
        print(f"⚠️ Cloudinary failed-jobs upload error: {str(ce)[:150]}")


def extract_video_path(result):
    if isinstance(result, (list, tuple)) and result:
        first = result[0]
        if isinstance(first, dict):
            return first.get("video") or first.get("path") or first.get("name")
        return first
    if isinstance(result, dict):
        return result.get("video") or result.get("path") or result.get("name")
    return result


def main():
    machine_id = int(sys.argv[1]) if len(sys.argv) > 1 else 1

    if not JOBS:
        print("❌ Jobs khali hai!")
        sys.exit(0)

    total_jobs = max(1, math.ceil(len(JOBS) / VIDEOS_PER_JOB))
    if machine_id < 1 or machine_id > total_jobs:
        print(f"❌ Job {machine_id} out of range (1-{total_jobs})")
        sys.exit(0)

    start = (machine_id - 1) * VIDEOS_PER_JOB
    end = min(start + VIDEOS_PER_JOB, len(JOBS))
    my_jobs = JOBS[start:end]

    print(f"🔁 Job {machine_id}/{total_jobs} | Jobs: {len(my_jobs)} | RUN_ID: {RUN_ID} | ROUND: {RETRY_ROUND} | SCALE: {SCALE}")

    try:
        ip = requests.get("https://api.ipify.org", timeout=10).text.strip()
        print(f"🌐 Job IP: {ip}")
    except Exception:
        pass

    client = make_client()
    failed_list = []
    video_count = 0

    for i, job in enumerate(my_jobs, 1):
        block_id = job.get("block_id")
        video_url = job.get("video_url") or job.get("url")

        print(f"\n🎬 Job {i}/{len(my_jobs)} — block: {block_id} | 4x")

        if not block_id or not video_url:
            print("⚠️ block_id/video_url missing — skip")
            failed_list.append(job)
            continue

        local_in = os.path.join(INPUT_DIR, f"{block_id}.mp4")
        try:
            print(f"⬇️ Download: {video_url}")
            download_video(video_url, local_in)
            print(f"✅ Input saved: {local_in} ({os.path.getsize(local_in)/1024:.1f} KB)")
        except Exception as e:
            print(f"❌ Download fail: {str(e)[:150]}")
            failed_list.append(job)
            continue

        prepped_in = prep_input_for_4k_cap(local_in, block_id)
        success = False

        for attempt in range(1, MAX_RETRIES + 1):
            try:
                print(f"⏳ Try {attempt}/{MAX_RETRIES} — RelayVSR 4x...")

                result = client.predict(
                    video_path={"video": handle_file(prepped_in)},
                    scale=SCALE,
                    api_name="/upscale_video",
                )

                video_path = extract_video_path(result)
                if not video_path or not os.path.exists(str(video_path)):
                    raise RuntimeError(f"Video path missing: {video_path}")

                filename = os.path.join(SAVE_DIR, f"video_{block_id}.mp4")
                shutil.copy(video_path, filename)
                video_count += 1
                print(f"🎉 Save: {filename} ({os.path.getsize(filename)/1024:.1f} KB)")

                try:
                    url = upload_to_cloudinary(filename, block_id)
                    print(f"☁️ Cloudinary: {url}")
                except Exception as ce:
                    print(f"⚠️ Cloudinary upload fail ({block_id}): {str(ce)[:150]}")
                    failed_list.append(job)
                    success = False
                    break

                success = True
                break

            except AppError as e:
                err = str(e).lower()
                print(f"⚠️ AppError (Try {attempt}/{MAX_RETRIES}): {str(e)[:150]}")
                if "quota" in err or "runs limit" in err or "zerogpu" in err or "capacity" in err:
                    print("⏸️ ZeroGPU quota/capacity issue — next try...")
                if attempt < MAX_RETRIES:
                    time.sleep(WAIT_SECONDS)

            except Exception as e:
                print(f"❌ Error (Try {attempt}/{MAX_RETRIES}): {str(e)[:150]}")
                if attempt < MAX_RETRIES:
                    time.sleep(WAIT_SECONDS)

        if not success:
            print(f"⏭️ {block_id} 5 baar fail — skip, failed list me")
            failed_list.append(job)

        time.sleep(2)

    if failed_list:
        with open(FAILED_FILE, "w", encoding="utf-8") as f:
            json.dump(failed_list, f, ensure_ascii=False, indent=2)
        print(f"\n📝 {len(failed_list)} failed jobs saved in {FAILED_FILE}")
        upload_failed_to_cloudinary(failed_list, machine_id)

    print(f"\n✅ Job {machine_id} complete: {video_count}/{len(my_jobs)} videos")


if __name__ == "__main__":
    main()
