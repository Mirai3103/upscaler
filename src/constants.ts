import path from "path";

export const CONCURRENCY = process.env.CONCURRENCY || "2";

// Bun có sẵn import.meta.dir → chính là __dirname của file hiện tại
export const CACHE_DIR = path.resolve(
  process.cwd(),
  process.env.CACHE_DIR || ".cache"
);

export const TEMP_DIR = path.resolve(
  process.cwd(),
  process.env.TEMP_DIR || ".temp"
);
export const UPSCALER_EXE = path.resolve(
  process.cwd(),
  process.env.UPSCALER_PATH || "realcugan/realcugan-ncnn-vulkan.exe"
);

export const TILE_HEIGHT = 1024;
