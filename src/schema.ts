import { z } from "@hono/zod-openapi";

export const upscaleQuerySchema = z.object({
  baseUrl: z
    .url()
    .refine((url) => url.startsWith("https://"), {
      message: "baseUrl must be a valid HTTPS URL",
    })
    .transform((url) =>
      url
        .toString()
        .replace("https://external-content.duckduckgo.com/iu/?u=", "")
    )
    .openapi({
      param: {
        name: "baseUrl",
        in: "query",
      },
      example: "https://example.com/image.jpg",
    }),
  scale: z
    .string()
    .nullish()
    .default("2")
    .transform(Number)
    .refine((n) => [2, 3, 4].includes(n), {
      message: "scale must be 2, 3, or 4",
    })

    .openapi({
      param: {
        name: "scale",
        in: "query",
      },
      example: "2",
      default: 2,
    }),
  modelname: z
    .string()
    .min(1, "modelname is required")
    .default("models-se")
    .openapi({
      param: {
        name: "modelname",
        in: "query",
      },
      example: "models-se",
    }),
  denoise: z
    .string()
    .nullish()
    .default("3")
    .transform(Number)
    .refine((n) => [-1, 0, 1, 2, 3].includes(n), {
      message: "denoise must be -1, 0, 1, 2, or 3",
    })
    .default(3)

    .openapi({
      param: {
        name: "denoise",
        in: "query",
      },
      example: "3",
      default: 3,
    }),
});
export type UpscaleQuerySchema = z.infer<typeof upscaleQuerySchema>;
