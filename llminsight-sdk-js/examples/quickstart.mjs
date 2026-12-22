// node examples/quickstart.mjs   (after `npm run build`; needs LLMINSIGHT_API_KEY and LLMINSIGHT_HOST)
import * as llminsight from "../dist/index.js";

llminsight.init({ environment: "development" });

const retrieve = llminsight.observe(
  async (question) => {
    await new Promise((r) => setTimeout(r, 40));
    return [`Reset links expire after 30 minutes. (${question})`];
  },
  { name: "retrieve-docs", type: "retrieval" },
);

const generate = llminsight.observe(
  async (question, docs) =>
    llminsight.span("llm-call", async (s) => {
      await new Promise((r) => setTimeout(r, 120));
      s.setModel("gpt-4o-mini", "openai").setUsage({ inputTokens: 180, outputTokens: 24 }).setTimeToFirstToken(60);
      return `Use the reset link within 30 minutes. Sources: ${docs.length}`;
    }, { type: "llm" }),
  { name: "generate-answer", type: "agent" },
);

const answer = llminsight.observe(
  async (question) => {
    llminsight.updateCurrentTrace({ sessionId: "demo-session", tags: ["quickstart", "js"] });
    return generate(question, await retrieve(question));
  },
  { name: "support-question", type: "agent" },
);

console.log(await answer("How long do reset links last?"));
console.log("delivered:", await llminsight.flush());
