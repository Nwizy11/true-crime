from flask import Flask, request, jsonify, send_file
import subprocess, os, uuid, requests, threading, json, urllib.parse

app = Flask(__name__)
JOBS = {}
OUTPUT_DIR = "/tmp/renders"
os.makedirs(OUTPUT_DIR, exist_ok=True)

def search_wikimedia_image(query):
    """Search Wikimedia Commons for a real image."""
    try:
        url = "https://en.wikipedia.org/w/api.php"
        params = {
            "action": "query",
            "titles": query,
            "prop": "pageimages",
            "pithumbsize": 1280,
            "format": "json",
            "origin": "*"
        }
        r = requests.get(url, params=params, timeout=10)
        pages = r.json()["query"]["pages"]
        for page in pages.values():
            if "thumbnail" in page:
                return page["thumbnail"]["source"]
    except:
        pass

    # Fallback: Wikimedia Commons search
    try:
        url = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "list": "search",
            "srsearch": query,
            "srnamespace": "6",
            "srlimit": "1",
            "prop": "imageinfo",
            "iiprop": "url",
            "format": "json",
            "origin": "*"
        }
        r = requests.get(url, params=params, timeout=10)
        results = r.json()["query"]["search"]
        if results:
            title = results[0]["title"]
            info_url = "https://commons.wikimedia.org/w/api.php"
            info_params = {
                "action": "query",
                "titles": title,
                "prop": "imageinfo",
                "iiprop": "url",
                "format": "json",
                "origin": "*"
            }
            r2 = requests.get(info_url, params=info_params, timeout=10)
            pages = r2.json()["query"]["pages"]
            for page in pages.values():
                if "imageinfo" in page:
                    return page["imageinfo"][0]["url"]
    except:
        pass

    return None

def download_image(url, path):
    """Download image and convert to jpg via ffmpeg."""
    try:
        headers = {"User-Agent": "TrueCrimeBot/1.0"}
        r = requests.get(url, headers=headers, timeout=15, stream=True)
        r.raise_for_status()
        raw = path + ".raw"
        with open(raw, 'wb') as f:
            for chunk in r.iter_content(8192):
                f.write(chunk)
        # Convert to exactly 1280x720 jpg
        subprocess.run([
            "ffmpeg", "-y", "-i", raw,
            "-vf", "scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720",
            "-q:v", "2", path
        ], capture_output=True, check=True)
        os.remove(raw)
        return True
    except:
        return False

def create_dark_fallback(path, index):
    """Create a dark atmospheric fallback image with FFmpeg."""
    colors = ["0x0a0000", "0x000a0a", "0x05000a", "0x0a0500", "0x000000"]
    color = colors[index % len(colors)]
    subprocess.run([
        "ffmpeg", "-y", "-f", "lavfi",
        "-i", f"color=c={color}:size=1280x720:rate=1:duration=1",
        "-vframes", "1", path
    ], capture_output=True)

def download_audio(audio_url, path):
    """Download audio file."""
    r = requests.get(audio_url, stream=True, timeout=60)
    r.raise_for_status()
    with open(path, 'wb') as f:
        for chunk in r.iter_content(8192):
            f.write(chunk)

def get_audio_duration(path):
    """Get audio duration in seconds."""
    r = subprocess.run([
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", path
    ], capture_output=True, text=True)
    return float(r.stdout.strip() or "60")

def ken_burns_filter(index, duration, total_images):
    """Generate Ken Burns pan+zoom effect filter for one image."""
    seg_duration = duration / total_images
    frames = int(seg_duration * 24)

    # Alternate between different zoom/pan directions for variety
    effects = [
        # Zoom in from center
        f"zoompan=z='min(zoom+0.0015,1.5)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1280x720:fps=24",
        # Pan left to right
        f"zoompan=z='1.3':x='if(gte(on,1),x+1.5,0)':y='ih/2-(ih/zoom/2)':d={frames}:s=1280x720:fps=24",
        # Zoom out from top
        f"zoompan=z='if(gte(on,1),max(zoom-0.0015,1.0),1.5)':x='iw/2-(iw/zoom/2)':y='0':d={frames}:s=1280x720:fps=24",
        # Pan right to left
        f"zoompan=z='1.3':x='if(gte(on,1),max(x-1.5,0),iw)':y='ih/2-(ih/zoom/2)':d={frames}:s=1280x720:fps=24",
        # Zoom in bottom corner
        f"zoompan=z='min(zoom+0.001,1.4)':x='iw-(iw/zoom)':y='ih-(ih/zoom)':d={frames}:s=1280x720:fps=24",
    ]
    return effects[index % len(effects)], seg_duration

def build_video(job_id, audio_url, title, hook, visual_queries):
    """Build documentary-style video with real images + Ken Burns + voiceover."""
    try:
        JOBS[job_id] = {"status": "processing", "step": "starting"}
        work = f"/tmp/{job_id}"
        os.makedirs(work, exist_ok=True)

        audio_path = f"{work}/audio.mp3"
        output_path = f"{OUTPUT_DIR}/{job_id}.mp4"

        # ── Step 1: Download audio ─────────────────────────────────────────
        JOBS[job_id]["step"] = "downloading_audio"
        download_audio(audio_url, audio_path)
        duration = get_audio_duration(audio_path)

        # ── Step 2: Fetch images for each visual query ─────────────────────
        JOBS[job_id]["step"] = "fetching_images"
        queries = visual_queries if visual_queries else [title]

        # Make sure we have enough images to cover the full duration
        # Target: one image every ~8 seconds
        target_count = max(len(queries), int(duration / 8) + 1)
        while len(queries) < target_count:
            queries.extend(queries)
        queries = queries[:target_count]

        image_paths = []
        for i, query in enumerate(queries):
            img_path = f"{work}/img_{i:03d}.jpg"
            img_url = search_wikimedia_image(query)
            success = False
            if img_url:
                success = download_image(img_url, img_path)
            if not success:
                create_dark_fallback(img_path, i)
            image_paths.append(img_path)

        # ── Step 3: Build video segments with Ken Burns effect ─────────────
        JOBS[job_id]["step"] = "rendering_segments"
        segment_paths = []
        total_images = len(image_paths)

        for i, img_path in enumerate(image_paths):
            seg_path = f"{work}/seg_{i:03d}.mp4"
            kb_filter, seg_dur = ken_burns_filter(i, duration, total_images)

            # Add crossfade-ready segment
            subprocess.run([
                "ffmpeg", "-y",
                "-loop", "1", "-i", img_path,
                "-vf", f"{kb_filter},format=yuv420p",
                "-t", str(seg_dur + 0.5),  # slight overlap for crossfade
                "-c:v", "libx264",
                "-preset", "fast",
                "-crf", "23",
                seg_path
            ], check=True, capture_output=True)
            segment_paths.append(seg_path)

        # ── Step 4: Concatenate segments with crossfade ────────────────────
        JOBS[job_id]["step"] = "concatenating"
        concat_path = f"{work}/concat.mp4"

        # Write concat list
        list_path = f"{work}/list.txt"
        with open(list_path, 'w') as f:
            for seg in segment_paths:
                f.write(f"file '{seg}'\n")

        subprocess.run([
            "ffmpeg", "-y",
            "-f", "concat", "-safe", "0",
            "-i", list_path,
            "-c:v", "libx264", "-preset", "fast",
            "-crf", "23",
            concat_path
        ], check=True, capture_output=True)

        # ── Step 5: Add dark overlay + title card + audio ──────────────────
        JOBS[job_id]["step"] = "adding_overlay"
        font = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
        safe_title = title.replace("'", "").replace(":", " -").replace('"', '')[:55]
        safe_hook = hook.replace("'", "").replace('"', '')[:90]

        overlay_filter = (
            # Slight dark vignette overlay for cinematic feel
            "vignette=PI/4,"
            # Dark color grade — more cinematic
            "eq=brightness=-0.05:contrast=1.1:saturation=0.7,"
            # Red bars top and bottom
            "drawbox=x=0:y=0:w=1280:h=5:color=red@1:t=fill,"
            "drawbox=x=0:y=715:w=1280:h=5:color=red@1:t=fill,"
            # Title card — shows first 8 seconds only
            f"drawbox=x=0:y=200:w=1280:h=160:color=black@0.65:t=fill:enable='lte(t,8)',"
            f"drawtext=fontfile={font}:text='TRUE CRIME'"
            f":fontcolor=red:fontsize=26:x=(w-text_w)/2:y=215"
            f":alpha='if(lt(t,1),t,if(lt(t,7),1,max(0,1-(t-7))))'"
            f":enable='lte(t,8)',"
            f"drawtext=fontfile={font}:text='{safe_title}'"
            f":fontcolor=white:fontsize=44:x=(w-text_w)/2:y=248"
            f":alpha='if(lt(t,1),0,if(lt(t,3),(t-1)/2,if(lt(t,7),1,max(0,1-(t-7)))))'"
            f":enable='lte(t,8)',"
            # Hook text — shows 9-16s
            f"drawbox=x=0:y=580:w=1280:h=80:color=black@0.7:t=fill:enable='between(t,9,16)',"
            f"drawtext=fontfile={font}:text='{safe_hook}'"
            f":fontcolor=0xeeeeee:fontsize=24:x=(w-text_w)/2:y=600"
            f":alpha='if(lt(t,9),0,if(lt(t,11),(t-9)/2,if(lt(t,15),1,max(0,1-(t-15)))))'"
            f":enable='between(t,9,16)',"
            # Watermark
            f"drawtext=fontfile={font}:text='truecrime101'"
            f":fontcolor=white@0.3:fontsize=18:x=w-160:y=h-30"
        )

        subprocess.run([
            "ffmpeg", "-y",
            "-i", concat_path,
            "-i", audio_path,
            "-vf", overlay_filter,
            "-c:v", "libx264", "-preset", "medium", "-crf", "22",
            "-c:a", "aac", "-b:a", "128k",
            "-shortest",
            "-movflags", "+faststart",
            output_path
        ], check=True, capture_output=True)

        # Cleanup
        import shutil
        shutil.rmtree(work, ignore_errors=True)

        JOBS[job_id] = {"status": "done", "file": output_path}

    except Exception as e:
        JOBS[job_id] = {"status": "error", "message": str(e)}


@app.route("/render", methods=["POST"])
def render():
    data = request.json
    if not data or "audio_url" not in data:
        return jsonify({"error": "Missing audio_url"}), 400

    job_id = str(uuid.uuid4())
    threading.Thread(target=build_video, args=(
        job_id,
        data["audio_url"],
        data.get("title", "True Crime Story"),
        data.get("hook", ""),
        data.get("visual_queries", [])
    )).start()

    return jsonify({"job_id": job_id, "status": "processing"}), 202


@app.route("/status/<job_id>")
def status(job_id):
    job = JOBS.get(job_id)
    if not job:
        return jsonify({"error": "Not found"}), 404
    return jsonify({"job_id": job_id, "status": job["status"],
                    "step": job.get("step", "")})


@app.route("/download/<job_id>")
def download(job_id):
    job = JOBS.get(job_id)
    if not job:
        return jsonify({"error": "Not found"}), 404
    if job["status"] != "done":
        return jsonify({"status": job["status"], "step": job.get("step", "")}), 425
    return send_file(job["file"], mimetype="video/mp4",
                     as_attachment=True, download_name=f"truecrime_{job_id[:8]}.mp4")


@app.route("/health")
def health():
    return jsonify({"status": "ok", "service": "True Crime Video Renderer v2"})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=10000)
