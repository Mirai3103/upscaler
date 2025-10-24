import PQueue from "p-queue";

const queue = new PQueue({
  concurrency: parseInt(process.env.CONCURRENCY || "2"),
});

export default queue;
