from PIL import Image
from fastapi.responses import FileResponse
from fastapi import FastAPI, Query, HTTPException
import requests
import uvicorn
import hashlib
import os
import subprocess
import tempfile
from pathlib import Path
import logging
import asyncio
from asyncio import Queue, Semaphore
import traceback
import time

# Configure detailed logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(funcName)s:%(lineno)d - %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


app = FastAPI(debug=True)

# --- Cấu hình ---
ROOT_DIR = Path(__file__).resolve().parent
CACHE_DIR = ROOT_DIR / ".cache"
UPSCALER_EXE = ROOT_DIR / "realcugan" / \
    "realcugan-ncnn-vulkan.exe"

CACHE_DIR.mkdir(exist_ok=True)

# --- Cấu hình xử lý đồng thời ---
MAX_CONCURRENT_REQUESTS = 3  # Có thể thay đổi: 1, 2, hoặc 3
processing_semaphore = Semaphore(MAX_CONCURRENT_REQUESTS)
request_queue = Queue()  # Queue FIFO để quản lý thứ tự request
active_requests = {}  # Theo dõi các request đang xử lý


@app.get("/")
def read_root():
    return {"Hello": "World", "status": "running", "available_slots": processing_semaphore._value}


@app.get("/status")
def get_status():
    """Get current processing status and queue information"""
    return {
        "status": "running",
        "max_concurrent_requests": MAX_CONCURRENT_REQUESTS,
        "available_processing_slots": processing_semaphore._value,
        "active_requests": MAX_CONCURRENT_REQUESTS - processing_semaphore._value,
        "queue_size": request_queue.qsize(),
        "active_request_ids": list(active_requests.keys()),
        "cache_directory": str(CACHE_DIR),
        "upscaler_executable": str(UPSCALER_EXE)
    }


@app.get("/queue")
def get_queue_status():
    current_time = time.time()

    # Tính thời gian xử lý cho các request đang active
    active_details = {}
    for req_id, info in active_requests.items():
        processing_duration = current_time - info["start_time"]
        active_details[req_id] = {
            "url": info["url"][:50] + "..." if len(info["url"]) > 50 else info["url"],
            "scale": info["scale"],
            "processing_duration_seconds": round(processing_duration, 2)
        }

    return {
        "queue_size": request_queue.qsize(),
        "max_concurrent": MAX_CONCURRENT_REQUESTS,
        "active_requests_count": len(active_requests),
        "available_slots": processing_semaphore._value,
        "active_request_details": active_details
    }


@app.post("/config/concurrent-limit")
def set_concurrent_limit(limit: int = Query(..., ge=1, le=3)):
    """Thay đổi số lượng request xử lý đồng thời (1-3)"""
    global MAX_CONCURRENT_REQUESTS, processing_semaphore

    old_limit = MAX_CONCURRENT_REQUESTS
    MAX_CONCURRENT_REQUESTS = limit

    # Tạo semaphore mới với giới hạn mới
    current_active = old_limit - processing_semaphore._value
    processing_semaphore = Semaphore(limit - current_active)

    return {
        "message": f"Concurrent limit updated to {limit}",
        "old_limit": old_limit,
        "new_limit": limit,
        "current_active_requests": current_active
    }


@app.get("/upscaler/")
async def upscale_image(baseUrl: str, s: int = Query(2, ge=2, le=4)):
    """
    Tải ảnh từ baseUrl, upscale bằng Real-ESRGAN.
    Nếu ảnh cao hơn 1500px -> chia tile theo chiều dọc, upscale từng phần, rồi ghép lại.
    Cache theo hash của baseUrl + scale.
    """
    global request_queue
    request_id = hashlib.sha256(
        f"{baseUrl}_{s}_{time.time()}".encode()).hexdigest()[:8]

    # Validate URL first
    if not baseUrl.startswith("http"):
        logger.error(f"[{request_id}] Invalid URL format: {baseUrl}")
        raise HTTPException(
            status_code=400, detail="baseUrl phải là URL hợp lệ (http/https).")

    # ---- Check Cache First (before queuing) ----
    hash_key = hashlib.sha256(baseUrl.encode()).hexdigest()
    cache_file = CACHE_DIR / f"{hash_key}_x{s}.jpg"
    if cache_file.exists():
        logger.info(
            f"[{request_id}] Cache hit! Returning cached file immediately: {cache_file.name}")
        return FileResponse(cache_file, media_type="image/jpeg")

    # Only proceed to queue if not cached
    logger.info(f"[{request_id}] Cache miss. Adding to processing queue.")

    # Thêm request vào queue FIFO
    await request_queue.put(request_id)

    # Chờ đến lượt xử lý theo thứ tự FIFO với client cancellation handling
    try:
        while True:
            try:
                # Lấy request đầu tiên trong queue
                current_request = await asyncio.wait_for(request_queue.get(), timeout=0.1)
                if current_request == request_id:
                    break
                else:
                    # Không phải lượt của mình, đưa lại vào queue
                    await request_queue.put(current_request)
                    await asyncio.sleep(0.1)
            except asyncio.TimeoutError:
                await asyncio.sleep(0.1)
    except asyncio.CancelledError:
        # Client cancelled request - remove from queue if still there
        logger.info(
            f"[{request_id}] Client cancelled request, cleaning up queue")
        # Try to remove from queue by creating a temporary queue without this request
        temp_queue = Queue()
        while not request_queue.empty():
            try:
                queued_request = request_queue.get_nowait()
                if queued_request != request_id:
                    await temp_queue.put(queued_request)
            except:
                break
        # Replace the queue
        request_queue = temp_queue
        raise

    async with processing_semaphore:
        # Thêm vào danh sách active requests
        active_requests[request_id] = {
            "url": baseUrl,
            "scale": s,
            "start_time": time.time()
        }

        start_time = time.time()

        try:
            # ---- Tải ảnh ----
            logger.info(
                f"[{request_id}] Cache miss. Downloading image from: {baseUrl}")
            headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/129.0.0.0 Safari/537.36",
                "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
                "Accept-Encoding": "gzip, deflate, br",
                "Accept-Language": "en-US,en;q=0.9,vi;q=0.8",
                "Referer": "https://manga18fx.com/",
                "Connection": "keep-alive",
            }
            try:
                download_start = time.time()
                resp = requests.get(
                    f"{baseUrl}", headers=headers, timeout=15)
                resp.raise_for_status()
                download_time = time.time() - download_start
                logger.info(
                    f"[{request_id}] Image downloaded successfully in {download_time:.2f}s, Size: {len(resp.content)} bytes")
            except requests.exceptions.Timeout as e:
                logger.error(f"[{request_id}] Download timeout: {str(e)}")
                raise HTTPException(
                    status_code=400, detail=f"Timeout khi tải ảnh: {e}")
            except requests.exceptions.RequestException as e:
                logger.error(f"[{request_id}] Download error: {str(e)}")
                logger.error(
                    f"[{request_id}] Full traceback: {traceback.format_exc()}")
                raise HTTPException(
                    status_code=400, detail=f"Lỗi tải ảnh: {e}")
            except Exception as e:
                logger.error(
                    f"[{request_id}] Unexpected download error: {str(e)}")
                logger.error(
                    f"[{request_id}] Full traceback: {traceback.format_exc()}")
                raise HTTPException(
                    status_code=400, detail=f"Lỗi không xác định khi tải ảnh: {e}")

            with tempfile.NamedTemporaryFile(delete=False, suffix=".jpg") as tmp_in:
                tmp_in.write(resp.content)
                tmp_in_path = tmp_in.name

            try:
                img = Image.open(tmp_in_path)
            except Exception as e:
                logger.error(f"[{request_id}] Failed to open image: {str(e)}")
                logger.error(
                    f"[{request_id}] Full traceback: {traceback.format_exc()}")
                os.remove(tmp_in_path)
                raise HTTPException(
                    status_code=400, detail=f"Lỗi đọc ảnh: {e}")

            width, height = img.size
            TILE_HEIGHT = 1024
            logger.info(
                f"[{request_id}] Image dimensions: {width}x{height}, Tile height: {TILE_HEIGHT}")

            # --- Nếu ảnh nhỏ, upscale 1 lần ---
            if height <= TILE_HEIGHT:

                result = await _upscale_single(tmp_in_path, cache_file, s, request_id)
                processing_time = time.time() - start_time
                logger.info(
                    f"[{request_id}] Processing completed in {processing_time:.2f}s")
                # Xóa khỏi danh sách active requests
                active_requests.pop(request_id, None)
                return result

            # --- Nếu ảnh lớn, chia tile ---
            logger.info(
                f"[{request_id}] Large image detected, splitting into tiles. Height: {height}px")
            tiles = []
            for i, top in enumerate(range(0, height, TILE_HEIGHT)):
                bottom = min(top + TILE_HEIGHT, height)
                tile = img.crop((0, top, width, bottom))
                tmp_tile_path = tempfile.NamedTemporaryFile(
                    delete=False, suffix=".jpg").name
                tile.save(tmp_tile_path, quality=95)
                tiles.append((top, tmp_tile_path))

            upscaled_tiles = []

            for i, (top, tile_path) in enumerate(tiles):

                out_tile_path = tempfile.NamedTemporaryFile(
                    delete=False, suffix=".jpg").name
                tile_start = time.time()
                await _run_realesrgan(tile_path, out_tile_path, s, request_id, i+1)
                tile_time = time.time() - tile_start
                logger.info(
                    f"[{request_id}] Tile {i+1} processed in {tile_time:.2f}s")
                upscaled_tiles.append((top * s, out_tile_path))
                os.remove(tile_path)

            # --- Ghép lại ---
            merge_start = time.time()
            upscaled_imgs = [Image.open(path) for _, path in sorted(
                upscaled_tiles, key=lambda x: x[0])]
            total_height = sum(im.height for im in upscaled_imgs)
            final_width = upscaled_imgs[0].width
            logger.info(
                f"[{request_id}] Final image dimensions: {final_width}x{total_height}")
            final_img = Image.new("RGB", (final_width, total_height))

            y_offset = 0
            for i, im in enumerate(upscaled_imgs):
                final_img.paste(im, (0, y_offset))
                y_offset += im.height
                im.close()

            final_img.save(cache_file, quality=95)
            merge_time = time.time() - merge_start

            # Dọn file tạm
            for _, path in upscaled_tiles:
                os.remove(path)
            os.remove(tmp_in_path)

            processing_time = time.time() - start_time

            # Xóa khỏi danh sách active requests
            active_requests.pop(request_id, None)
            return FileResponse(cache_file, media_type="image/jpeg")

        except asyncio.CancelledError:
            # Client cancelled during processing
            logger.info(
                f"[{request_id}] Client cancelled request during processing, cleaning up")
            # Cleanup on cancellation
            try:
                if 'tmp_in_path' in locals():
                    os.remove(tmp_in_path)
                if 'upscaled_tiles' in locals():
                    for _, path in upscaled_tiles:
                        if os.path.exists(path):
                            os.remove(path)
            except Exception as cleanup_error:
                logger.error(
                    f"[{request_id}] Error during cleanup: {cleanup_error}")
            # Xóa khỏi danh sách active requests khi bị cancel
            active_requests.pop(request_id, None)
            raise
        except Exception as e:
            logger.error(
                f"[{request_id}] Unexpected error during processing: {str(e)}")
            logger.error(
                f"[{request_id}] Full traceback: {traceback.format_exc()}")
            # Cleanup on error
            try:
                if 'tmp_in_path' in locals():
                    os.remove(tmp_in_path)
                if 'upscaled_tiles' in locals():
                    for _, path in upscaled_tiles:
                        if os.path.exists(path):
                            os.remove(path)
            except Exception as cleanup_error:
                logger.error(
                    f"[{request_id}] Error during cleanup: {cleanup_error}")
            # Xóa khỏi danh sách active requests khi có lỗi
            active_requests.pop(request_id, None)
            raise


# --- Helper: upscale 1 ảnh ---
async def _upscale_single(input_path: str, output_path: Path, scale: int, request_id: str):

    try:
        tmp_out = tempfile.NamedTemporaryFile(delete=False, suffix=".jpg").name
        await _run_realesrgan(input_path, tmp_out, scale, request_id)

        os.replace(tmp_out, output_path)

        try:
            os.remove(input_path)
        except Exception as e:
            pass

        return FileResponse(output_path, media_type="image/jpeg")
    except Exception as e:
        logger.error(f"[{request_id}] Error in single image upscale: {str(e)}")
        logger.error(
            f"[{request_id}] Full traceback: {traceback.format_exc()}")
        # Cleanup on error
        try:
            if os.path.exists(input_path):
                os.remove(input_path)
            if 'tmp_out' in locals() and os.path.exists(tmp_out):
                os.remove(tmp_out)
        except Exception as cleanup_error:
            logger.error(
                f"[{request_id}] Error during cleanup: {cleanup_error}")
        raise


# --- Helper: chạy realesrgan ---
async def _run_realesrgan(input_path: str, output_path: str, scale: int, request_id: str, tile_num: int = None):
    tile_info = f" (tile {tile_num})" if tile_num else ""
    logger.info(
        f"[{request_id}] Starting RealCUGAN upscale{tile_info}: {input_path} -> {output_path}")

    cmd = [
        str(UPSCALER_EXE),
        "-i", input_path,
        "-o", output_path,
        "-s", str(scale),
        "-n", "3",
        "-f", "jpg",
        "-m", "models-se"
    ]

    try:
        # Sử dụng asyncio.create_subprocess_exec để chạy subprocess async
        process_start = time.time()
        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        stdout, stderr = await process.communicate()
        process_time = time.time() - process_start

        if process.returncode != 0:
            stderr_text = stderr.decode(errors='ignore')
            logger.error(
                f"[{request_id}] RealCUGAN failed{tile_info} (return code: {process.returncode})")
            logger.error(
                f"[{request_id}] RealCUGAN stderr{tile_info}: {stderr_text}")
            logger.error(
                f"[{request_id}] RealCUGAN stdout{tile_info}: {stdout.decode(errors='ignore')}")
            raise HTTPException(
                status_code=500,
                detail=f"Lỗi RealCUGAN{tile_info}: {stderr_text}"
            )

        # Check if output file was created
        if not os.path.exists(output_path):
            logger.error(
                f"[{request_id}] RealCUGAN completed but output file not found{tile_info}: {output_path}")
            raise HTTPException(
                status_code=500,
                detail=f"RealCUGAN hoàn thành nhưng không tạo được file đầu ra{tile_info}"
            )

        output_size = os.path.getsize(output_path)
        logger.info(
            f"[{request_id}] RealCUGAN completed{tile_info} in {process_time:.2f}s, output size: {output_size} bytes")

    except HTTPException:
        raise
    except Exception as e:
        logger.error(
            f"[{request_id}] Unexpected error in RealCUGAN{tile_info}: {str(e)}")
        logger.error(
            f"[{request_id}] Full traceback: {traceback.format_exc()}")
        raise HTTPException(
            status_code=500, detail=f"Lỗi không xác định trong RealCUGAN{tile_info}: {str(e)}")


@app.on_event("startup")
async def startup_event():
    logger.info("=== Upscaler Service Starting ===")
    logger.info(f"Cache directory: {CACHE_DIR}")
    logger.info(f"Upscaler executable: {UPSCALER_EXE}")
    logger.info(f"Max concurrent requests: {MAX_CONCURRENT_REQUESTS}")
    logger.info(f"FIFO queue processing enabled")
    logger.info("=== Service Ready ===")


@app.on_event("shutdown")
async def shutdown_event():
    logger.info("=== Upscaler Service Shutting Down ===")
    logger.info("=== Service Stopped ===")

if __name__ == "__main__":
    logger.info("Starting Upscaler FastAPI server...")
    uvicorn.run(app, host="0.0.0.0", port=8000)
