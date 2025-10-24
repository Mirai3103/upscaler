import sharp from "sharp";
import { CACHE_DIR, TEMP_DIR, TILE_HEIGHT, UPSCALER_EXE } from "./constants";
import { UpscaleQuerySchema } from "./schema";
import { hashString } from "./utils";
import { spawn } from "child_process";
import { imageSize } from "image-size";
import path from "path";
import fs from "fs/promises";
import queue from "./queue";
export async function handleUpscale(
  payload: UpscaleQuerySchema
): Promise<string> {
  const name = `${payload.baseUrl}_${payload.scale}_${payload.modelname}_${payload.denoise}`;
  const hash = hashString(name);
  const cacheFile = `${CACHE_DIR}/${hash}.jpg`;
  if (await Bun.file(cacheFile).exists()) {
    return cacheFile;
  }
  const tempFile = `${TEMP_DIR}/${hash}.jpg`;
  const response = await fetch(payload.baseUrl, {
    headers: {
      "User-Agent":
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36",
      Referer: "https://pubtranxzyzz.store",
      Accept: "*/*",
    },
  });
  if (!response.ok) {
    throw new Error("Failed to fetch image");
  }
  const arrayBuffer = await response.arrayBuffer();
  const buffer = Buffer.from(arrayBuffer);
  console.log(payload.baseUrl);
  const size = imageSize(buffer);
  if (size.height > TILE_HEIGHT) {
    console.log("Upscale with tile");
    return await queue.add(() =>
      handleUpscaleWithTile(
        buffer,
        cacheFile,
        payload.scale,
        payload.modelname,
        payload.denoise
      )
    );
  }
  await Bun.write(tempFile, buffer);

  await queue.add(() =>
    handleUpscaleSingle(
      tempFile,
      cacheFile,
      payload.scale,
      payload.modelname,
      payload.denoise
    )
  );
  Bun.file(tempFile).delete();
  return cacheFile;
}

export async function handleUpscaleWithTile(
  buffer: Buffer,
  outputPath: string,
  scale: number,
  modelname: string,
  denoise: number
): Promise<string> {
  const img = sharp(buffer);
  const metadata = await img.metadata();

  if (!metadata.width || !metadata.height) {
    throw new Error("Không đọc được kích thước ảnh");
  }

  const { width, height } = metadata;
  const numTiles = Math.ceil(height / TILE_HEIGHT);

  // 1️⃣ Tạo temp input & output directory riêng
  const sessionId = Bun.randomUUIDv7();
  const inputDir = path.resolve(TEMP_DIR, `tiles_in_${sessionId}`);
  const outputDir = path.resolve(TEMP_DIR, `tiles_out_${sessionId}`);
  await fs.mkdir(inputDir, { recursive: true });
  await fs.mkdir(outputDir, { recursive: true });

  // 2️⃣ Cắt ảnh thành tile JPG
  const tileNames: string[] = [];
  for (let i = 0; i < numTiles; i++) {
    const top = i * TILE_HEIGHT;
    const h = Math.min(TILE_HEIGHT, height - top);

    const tileName = `${String(i).padStart(3, "0")}.jpg`;
    const tilePath = path.join(inputDir, tileName);

    await img
      .clone()
      .extract({ top, left: 0, width, height: h })
      .jpeg({ quality: 90 }) // encode nhanh hơn
      .toFile(tilePath);

    tileNames.push(tileName);
  }

  console.log(`📦 Created ${tileNames.length} tiles in ${inputDir}`);

  // 3️⃣ Gọi Real-CUGAN upscale toàn thư mục
  const args = [
    "-i",
    inputDir,
    "-o",
    outputDir,
    "-s",
    String(scale),
    "-n",
    String(denoise),
    "-f",
    "jpg",
    "-m",
    modelname,
  ];

  console.log(`🚀 Running: ${UPSCALER_EXE} ${args.join(" ")}`);
  await runProcess(UPSCALER_EXE, args);

  // 4️⃣ Merge lại các tile upscale (tiết kiệm RAM)
  const upscaledTilePaths = tileNames.map((n) => path.join(outputDir, n));

  const metas = await Promise.all(
    upscaledTilePaths.map((p) => sharp(p).metadata())
  );

  const totalHeight = metas.reduce((sum, m) => sum + (m.height ?? 0), 0);
  const finalWidth = metas[0].width ?? width * scale;

  let yOffset = 0;
  const composites = upscaledTilePaths.map((tilePath, i) => {
    const comp = {
      input: path.resolve(tilePath), // dùng file path, không cần load buffer
      top: yOffset,
      left: 0,
    };
    yOffset += metas[i].height ?? 0;
    return comp;
  });

  await sharp({
    create: {
      width: finalWidth,
      height: totalHeight,
      channels: 3,
      background: { r: 0, g: 0, b: 0 },
    },
  })
    .composite(composites)
    .jpeg({ quality: 95 })
    .toFile(outputPath);

  // 5️⃣ Dọn dẹp thư mục tạm
  await fs.rm(inputDir, { recursive: true, force: true });
  await fs.rm(outputDir, { recursive: true, force: true });

  console.log(`✅ Hoàn tất upscale ${numTiles} tile → ${outputPath}`);
  return outputPath;
}

async function runProcess(cmd: string, args: string[]): Promise<void> {
  await new Promise((resolve, reject) => {
    const child = spawn(cmd, args);
    child.stdout.on("data", (d) => process.stdout.write(d));
    child.stderr.on("data", (d) => process.stderr.write(d));
    child.on("close", (code) =>
      code === 0 ? resolve(null) : reject(new Error(`Exit code ${code}`))
    );
  });
}
async function handleUpscaleSingle(
  inputPath: string,
  outputPath: string,
  scale: number,
  modelname: string,
  denoise: number
): Promise<string> {
  const cmd = [
    "-i",
    inputPath,
    "-o",
    outputPath,
    "-s",
    scale.toString(),
    "-n",
    denoise.toString(),
    "-f",
    "jpg",
    "-m",
    modelname,
    "-g",
    "0",
    "-t",
    "200",
    "-j",
    "2:8:2",
  ];
  console.log(UPSCALER_EXE + " " + cmd.join(" "));
  const child = spawn(UPSCALER_EXE, cmd);
  child.stdout.on("data", (data) => {
    console.log(data.toString());
  });
  child.stderr.on("data", (data) => {
    console.error(data.toString());
  });
  await new Promise((resolve, reject) => {
    child.on("close", (code) => {
      if (code === 0) {
        resolve(outputPath);
      } else {
        reject(new Error(`RealCUGAN failed with code ${code}`));
      }
    });
  });
  return outputPath;
}
