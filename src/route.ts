import { createRoute } from "@hono/zod-openapi";
import { upscaleQuerySchema } from "./schema";
import z4 from "zod";

export const imageUpscalerRoute = createRoute({
  method: "get",
  path: "/upscaler",
  request: {
    query: upscaleQuerySchema,
  },
  responses: {
    200: {
      content: {
        "image/jpeg": {
          schema: z4.string(),
        },
      },
      description: "Retrieve the image",
    },
  },
});
