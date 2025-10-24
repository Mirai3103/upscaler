import { OpenAPIHono } from "@hono/zod-openapi";
import { imageUpscalerRoute } from "./route";
import { swaggerUI } from "@hono/swagger-ui";
import { handleUpscale } from "./service";
import { CACHE_DIR, TEMP_DIR } from "./constants";
import fs from "fs/promises";
const app = new OpenAPIHono();

app.openapi(imageUpscalerRoute, async (c) => {
  const filePath = await handleUpscale(c.req.valid("query"));
  const file = Bun.file(filePath);

  // set header đúng kiểu ảnh
  c.header("Content-Type", "image/jpeg");

  // Bun hỗ trợ stream trực tiếp file (zero-copy)
  return c.body(file.stream());
});
app.delete("/clear-cache", async (c) => {
  await fs.rm(CACHE_DIR, { recursive: true, force: true });
  await fs.mkdir(CACHE_DIR, { recursive: true });
  await fs.rm(TEMP_DIR, { recursive: true, force: true });
  await fs.mkdir(TEMP_DIR, { recursive: true });
  return c.json({ message: "Cache cleared" });
});

app.doc("/doc", {
  openapi: "3.0.0",
  info: {
    version: "1.0.0",
    title: "My API",
  },
});
app.get("/ui", swaggerUI({ url: "/doc" }));
export default app;
