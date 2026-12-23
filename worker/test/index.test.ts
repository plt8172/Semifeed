import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import worker, { Env, handleAction, processPending, serveMedia, startNextAuto } from "../src/index";
import { cardBlocks, verifySlackSignature } from "../src/slack";

const SECRET = "test-signing-secret";
const KEY = "2026-10-19/381bbabb74";

class MemoryKV {
  data = new Map<string, string>();
  async get(key: string) {
    return this.data.get(key) ?? null;
  }
  async put(key: string, value: string) {
    this.data.set(key, value);
  }
  async delete(key: string) {
    this.data.delete(key);
  }
  async list({ prefix }: { prefix: string }) {
    return { keys: [...this.data.keys()].filter((k) => k.startsWith(prefix)).map((name) => ({ name })) };
  }
}

function makeEnv(kv = new MemoryKV()): Env & { STATE: MemoryKV } {
  return {
    SLACK_SIGNING_SECRET: SECRET,
    SLACK_BOT_TOKEN: "xoxb-test",
    IG_ACCESS_TOKEN: "ig-secret-token",
    IG_USER_ID: "1784",
    IG_API_VERSION: "v25.0",
    CARDS_BASE_URL: "https://raw.example/cards",
    AUTO_PUBLISH: "true",
    AUTO_PUBLISH_DELAY_MIN: "10",
    AUTOPOST_QUEUE_URL: "https://raw.example/state/autopost.json",
    STATE: kv as unknown as KVNamespace & MemoryKV,
  } as Env & { STATE: MemoryKV };
}

function payload(actionId: string, value = KEY) {
  return {
    type: "block_actions",
    user: { id: "U1" },
    channel: { id: "C1" },
    message: {
      ts: "1760000000.000100",
      blocks: [
        { type: "image", block_id: "img", image_url: "https://raw.example/cards/x.jpg", alt_text: "t", image_width: 1080, fallback: "x" },
        { type: "section", block_id: "cap", text: { type: "mrkdwn", text: "caption" } },
        { type: "actions", block_id: "semifeed_review", elements: [] },
      ],
    },
    actions: [{ action_id: actionId, value }],
  };
}

async function sign(body: string, timestamp: string) {
  const key = await crypto.subtle.importKey("raw", new TextEncoder().encode(SECRET), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const mac = await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(`v0:${timestamp}:${body}`));
  return "v0=" + [...new Uint8Array(mac)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

type Call = { url: string; method: string; body: string };

/** 외부 호출을 기록하고 Instagram·GitHub·Slack 응답을 흉내 낸다. */
function mockFetch(containerStatuses: string[]) {
  const calls: Call[] = [];
  const fetchMock = vi.fn(async (input: string, init?: RequestInit) => {
    const url = String(input);
    calls.push({ url, method: init?.method ?? "GET", body: init?.body ? String(init.body) : "" });
    const json = (data: unknown) => new Response(JSON.stringify(data), { status: 200 });
    if (url.endsWith("-reel.json")) return json({ caption: "릴스 캡션", type: "reel" });
    if (url.endsWith(".json")) return json({ caption: "캡션 #반도체" });
    if (url.includes("chat.update")) return json({ ok: true });
    if (url.endsWith("/1784/media")) return json({ id: "container1" });
    if (url.includes("/container1?")) return json({ status_code: containerStatuses.shift() ?? "FINISHED" });
    if (url.endsWith("/media_publish")) return json({ id: "media1" });
    if (url.includes("/media1?")) return json({ permalink: "https://www.instagram.com/p/abc/" });
    return new Response("not found", { status: 404 });
  });
  vi.stubGlobal("fetch", fetchMock);
  return calls;
}

const slackUpdates = (calls: Call[]) => calls.filter((c) => c.url.includes("chat.update")).map((c) => JSON.parse(c.body));
const fastPoll = { deadlineMs: 50, intervalMs: 1 };

afterEach(() => vi.unstubAllGlobals());

describe("verifySlackSignature", () => {
  it("accepts a valid signature and rejects tampering or stale timestamps", async () => {
    const now = 1_760_000_000;
    const body = "payload=%7B%7D";
    const sig = await sign(body, String(now));
    expect(await verifySlackSignature(SECRET, String(now), body, sig, now)).toBe(true);
    expect(await verifySlackSignature(SECRET, String(now), body + "x", sig, now)).toBe(false);
    expect(await verifySlackSignature(SECRET, String(now), body, sig, now + 600)).toBe(false);
    expect(await verifySlackSignature(SECRET, null, body, sig, now)).toBe(false);
  });
});

describe("fetch handler", () => {
  let waited: Promise<unknown>[];
  const ctx = () => ({ waitUntil: (p: Promise<unknown>) => waited.push(p), passThroughOnException() {} }) as unknown as ExecutionContext;
  beforeEach(() => (waited = []));

  async function request(body: string, signature?: string) {
    const ts = String(Math.floor(Date.now() / 1000));
    return new Request("https://semifeed.workers.dev/", {
      method: "POST",
      headers: { "X-Slack-Request-Timestamp": ts, "X-Slack-Signature": signature ?? (await sign(body, ts)) },
      body,
    });
  }

  it("rejects unsigned requests", async () => {
    const res = await worker.fetch(await request("payload=%7B%7D", "v0=bad"), makeEnv(), ctx());
    expect(res.status).toBe(401);
    expect(waited).toHaveLength(0);
  });

  it("acks immediately and ignores malformed card keys", async () => {
    const body = "payload=" + encodeURIComponent(JSON.stringify(payload("approve", "../../etc/passwd")));
    const res = await worker.fetch(await request(body), makeEnv(), ctx());
    expect(res.status).toBe(200);
    expect(waited).toHaveLength(0);
  });

  it("acks and continues the work in waitUntil", async () => {
    mockFetch([]);
    const body = "payload=" + encodeURIComponent(JSON.stringify(payload("reject")));
    const res = await worker.fetch(await request(body), makeEnv(), ctx());
    expect(res.status).toBe(200);
    expect(waited).toHaveLength(1);
    await Promise.all(waited);
  });
});

describe("handleAction", () => {
  it("publishes an approved card with the raw image URL and caption", async () => {
    const calls = mockFetch(["IN_PROGRESS", "FINISHED"]);
    const env = makeEnv();
    await handleAction(env, "approve", KEY, payload("approve") as never, fastPoll);

    const create = calls.find((c) => c.url.endsWith("/1784/media"))!;
    const params = new URLSearchParams(create.body);
    expect(params.get("image_url")).toBe(`https://raw.example/cards/${KEY}.jpg`);
    expect(params.get("caption")).toBe("캡션 #반도체");
    expect(calls.some((c) => c.url.endsWith("/media_publish"))).toBe(true);

    const updates = slackUpdates(calls);
    expect(updates[0].text).toContain("게시 중");
    expect(updates.at(-1).text).toContain("https://www.instagram.com/p/abc/");
    // 읽기 전용 필드를 뺀 이미지 블록과 캡션은 남고, 버튼은 사라진다.
    expect(updates.at(-1).blocks[0]).toEqual({ type: "image", block_id: "img", image_url: "https://raw.example/cards/x.jpg", alt_text: "t" });
    expect(updates.at(-1).blocks.some((b: { block_id?: string }) => b.block_id === "semifeed_review")).toBe(false);
    expect(env.STATE.data.get(`card:${KEY}`)).toBe("published");
  });

  it("publishes a reel card as REELS with the Worker media URL and the cover image", async () => {
    const calls = mockFetch(["IN_PROGRESS", "FINISHED"]);
    const env = { ...makeEnv(), PUBLIC_URL: "https://semifeed.example.dev/" };
    const key = "2026-12-23/24a98f7e9d-reel";
    await handleAction(env, "approve", key, payload("approve", key) as never, fastPoll);

    const params = new URLSearchParams(calls.find((c) => c.url.endsWith("/1784/media"))!.body);
    expect(params.get("media_type")).toBe("REELS");
    expect(params.get("video_url")).toBe(`https://semifeed.example.dev/media/${key}.mp4`);
    expect(params.get("cover_url")).toBe(`https://raw.example/cards/${key}.jpg`);
    expect(params.get("share_to_feed")).toBe("true");
    expect(params.get("image_url")).toBeNull();
    expect(params.get("caption")).toBe("릴스 캡션");
    expect(env.STATE.data.get(`card:${key}`)).toBe("published");
  });

  it("fails a reel card when PUBLIC_URL is missing instead of posting it as an image", async () => {
    const calls = mockFetch([]);
    const env = makeEnv();
    const key = "2026-12-23/24a98f7e9d-reel";
    await handleAction(env, "approve", key, payload("approve", key) as never, fastPoll);
    expect(calls.some((c) => c.url.endsWith("/1784/media"))).toBe(false);
    expect(env.STATE.data.get(`card:${key}`)).toBe("failed");
  });

  it("does not publish twice", async () => {
    const calls = mockFetch([]);
    const env = makeEnv();
    env.STATE.data.set(`card:${KEY}`, "published");
    await handleAction(env, "approve", KEY, payload("approve") as never, fastPoll);
    expect(calls).toHaveLength(0);
  });

  it("rejects without calling Instagram", async () => {
    const calls = mockFetch([]);
    const env = makeEnv();
    await handleAction(env, "reject", KEY, payload("reject") as never, fastPoll);
    expect(calls.some((c) => c.url.includes("instagram"))).toBe(false);
    expect(slackUpdates(calls)[0].text).toContain("반려");
  });

  it("hands slow containers to the cron, which publishes them later", async () => {
    const calls = mockFetch(Array(100).fill("IN_PROGRESS"));
    const env = makeEnv();
    await handleAction(env, "approve", KEY, payload("approve") as never, fastPoll);
    expect(env.STATE.data.has(`pending:${KEY}`)).toBe(true);
    expect(calls.some((c) => c.url.endsWith("/media_publish"))).toBe(false);

    const later = mockFetch(["FINISHED"]);
    await processPending(env);
    expect(later.some((c) => c.url.endsWith("/media_publish"))).toBe(true);
    expect(env.STATE.data.has(`pending:${KEY}`)).toBe(false);
    expect(env.STATE.data.get(`card:${KEY}`)).toBe("published");
  });

  it("restores the buttons when publishing fails", async () => {
    const calls = mockFetch(["ERROR"]);
    const env = makeEnv();
    await handleAction(env, "approve", KEY, payload("approve") as never, fastPoll);
    const last = slackUpdates(calls).at(-1);
    expect(last.text).toContain("게시 실패");
    expect(last.blocks.at(-1).block_id).toBe("semifeed_review");
    // 자동 게시가 다시 시도하지 않도록 "failed"로 남긴다. 수동 [승인]은 다시 된다.
    expect(env.STATE.data.get(`card:${KEY}`)).toBe("failed");
    const retry = mockFetch(["FINISHED"]);
    await handleAction(env, "approve", KEY, payload("approve") as never, fastPoll);
    expect(retry.some((c) => c.url.endsWith("/media_publish"))).toBe(true);
  });

  it("treats a publish that errors but actually went through as published (no second publish)", async () => {
    const calls = mockFetch(["FINISHED", "PUBLISHED"]);
    const inner = globalThis.fetch;
    vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
      if (String(url).endsWith("/media_publish")) {
        calls.push({ url: String(url), method: "POST", body: String(init?.body) });
        return new Response(JSON.stringify({ error: { message: "Application request limit reached", code: 4 } }), { status: 400 });
      }
      return inner(url, init);
    });
    const env = makeEnv();
    await handleAction(env, "approve", KEY, payload("approve") as never, fastPoll);
    expect(calls.filter((c) => c.url.endsWith("/media_publish"))).toHaveLength(1);
    expect(env.STATE.data.get(`card:${KEY}`)).toBe("published");
    const last = slackUpdates(calls).at(-1);
    expect(last.text).toContain("게시 완료");
    expect(last.blocks.some((b: { block_id?: string }) => b.block_id === "semifeed_review")).toBe(false);
  });

  it("waits out a rate limit without restoring the buttons, then checks before publishing again", async () => {
    const calls = mockFetch(["FINISHED"]);
    const inner = globalThis.fetch;
    const limited = () => new Response(JSON.stringify({ error: { message: "Application request limit reached", code: 4 } }), { status: 400 });
    vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
      if (String(url).endsWith("/media_publish")) {
        calls.push({ url: String(url), method: "POST", body: String(init?.body) });
        return limited();
      }
      if (String(url).includes("/container1?") && calls.some((c) => c.url.endsWith("/media_publish"))) return limited();
      return inner(url, init);
    });
    const env = makeEnv();
    await handleAction(env, "approve", KEY, payload("approve") as never, fastPoll);
    const last = slackUpdates(calls).at(-1);
    expect(last.text).toContain("호출 한도");
    expect(last.blocks.some((b: { block_id?: string }) => b.block_id === "semifeed_review")).toBe(false);
    expect(env.STATE.data.get(`card:${KEY}`)).toBe("publishing");

    const during = mockFetch([]);
    await processPending(env);
    env.STATE.data.delete(`card:${KEY}`);
    await handleAction(env, "approve", KEY, payload("approve") as never, fastPoll);
    expect(during).toHaveLength(0);

    env.STATE.data.delete("ig_cooldown_until");
    const after = mockFetch(["PUBLISHED"]);
    await processPending(env);
    expect(after.some((c) => c.url.endsWith("/media_publish"))).toBe(false);
    expect(after.some((c) => c.url.endsWith("/1784/media"))).toBe(false);
    expect(env.STATE.data.get(`card:${KEY}`)).toBe("published");
  });

  it("retries a container that could not be created because of the rate limit", async () => {
    const calls = mockFetch([]);
    const inner = globalThis.fetch;
    vi.stubGlobal("fetch", async (url: string, init?: RequestInit) =>
      String(url).endsWith("/1784/media")
        ? new Response(JSON.stringify({ error: { message: "Application request limit reached", code: 4 } }), { status: 400 })
        : inner(url, init),
    );
    const env = makeEnv();
    await handleAction(env, "approve", KEY, payload("approve") as never, fastPoll);
    expect(slackUpdates(calls).at(-1).text).toContain("호출 한도");
    env.STATE.data.delete("ig_cooldown_until");
    const later = mockFetch(["FINISHED"]);
    await processPending(env);
    expect(later.filter((c) => c.url.endsWith("/1784/media"))).toHaveLength(1);
    expect(env.STATE.data.get(`card:${KEY}`)).toBe("published");
  });

  it("uses the refreshed token from KV when present", async () => {
    const calls: { auth: string | null; url: string }[] = [];
    mockFetch(["FINISHED"]);
    const inner = globalThis.fetch;
    vi.stubGlobal("fetch", (url: string, init?: RequestInit) => {
      calls.push({ url: String(url), auth: new Headers(init?.headers).get("Authorization") });
      return inner(url, init);
    });
    const env = makeEnv();
    env.STATE.data.set("ig_token", "refreshed-token");
    await handleAction(env, "approve", KEY, payload("approve") as never, fastPoll);
    expect(calls.find((c) => c.url.endsWith("/media"))!.auth).toBe("Bearer refreshed-token");
  });
});

describe("startNextAuto", () => {
  const NOW = Date.parse("2026-12-07T00:00:00Z");
  const minutesAgo = (m: number) => new Date(NOW - m * 60_000).toISOString();
  const KEY2 = "2026-10-19/second";
  // 게시 진행 중 12시간 제한은 실제 시계(Date.now)로 잰다. NOW에 맞춰 두지 않으면 날짜가 지나며 테스트가 깨진다.
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"], shouldAdvanceTime: true });
    vi.setSystemTime(NOW);
  });
  afterEach(() => vi.useRealTimers());

  /** mockFetch에 자동 게시 대기열 응답을 더한다. */
  function withQueue(items: unknown[], statuses: string[] = ["FINISHED", "FINISHED"]) {
    const calls = mockFetch(statuses);
    const inner = globalThis.fetch;
    vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
      if (String(url).endsWith("/state/autopost.json")) {
        calls.push({ url: String(url), method: "GET", body: "" });
        return new Response(JSON.stringify({ items }), { status: 200 });
      }
      return inner(url, init);
    });
    return calls;
  }
  const published = (calls: Call[]) => calls.filter((c) => c.url.endsWith("/media_publish")).length;

  it("publishes the oldest due card, one per run, and updates its Slack message", async () => {
    const env = makeEnv();
    const items = [
      { key: KEY2, channel: "C0CD6SFCFS8", ts: "1760000001.000200", queued_at: minutesAgo(11) },
      { key: KEY, channel: "C0CD6SFCFS8", ts: "1760000000.000100", queued_at: minutesAgo(12) },
    ];
    const calls = withQueue(items);
    await startNextAuto(env, fastPoll, NOW);
    expect(published(calls)).toBe(1);
    expect(env.STATE.data.get(`card:${KEY}`)).toBe("published");
    expect(env.STATE.data.has(`card:${KEY2}`)).toBe(false);
    const last = slackUpdates(calls).at(-1);
    expect(last.ts).toBe("1760000000.000100");
    expect(last.text).toContain("게시 완료");
    expect(last.text).toContain("자동 게시");
    // 게시가 끝나면 [지금 게시][반려] 버튼은 사라진다.
    expect(slackUpdates(calls).every((u: { blocks: { block_id?: string }[] }) => !u.blocks.some((b) => b.block_id === "semifeed_review"))).toBe(true);
    expect(last.blocks[0].image_url).toBe(`https://raw.example/cards/${KEY}.jpg`);

    const next = withQueue(items);
    await startNextAuto(env, fastPoll, NOW);
    expect(published(next)).toBe(1);
    expect(env.STATE.data.get(`card:${KEY2}`)).toBe("published");

    // 둘 다 끝났으면 더 게시하지 않는다.
    const again = withQueue(items);
    await startNextAuto(env, fastPoll, NOW);
    expect(published(again)).toBe(0);
  });

  it("waits for the delay, skips rejected or stale cards, and does nothing when turned off", async () => {
    const env = makeEnv();
    env.STATE.data.set(`card:${KEY2}`, "rejected");
    const items = [
      { key: KEY, channel: "C0CD6SFCFS8", ts: "1760000000.000100", queued_at: minutesAgo(5) },
      { key: KEY2, channel: "C0CD6SFCFS8", ts: "1760000001.000200", queued_at: minutesAgo(30) },
      { key: "2026-10-18/old", channel: "C0CD6SFCFS8", ts: "1760000002.000300", queued_at: minutesAgo(60 * 25) },
      { key: "../../etc", channel: "C0CD6SFCFS8", ts: "1760000003.000400", queued_at: minutesAgo(30) },
    ];
    let calls = withQueue(items);
    await startNextAuto(env, fastPoll, NOW);
    expect(calls.some((c) => c.url.includes("instagram"))).toBe(false);

    env.AUTO_PUBLISH = "false";
    calls = withQueue(items);
    await startNextAuto(env, fastPoll, NOW + 10 * 60_000);
    expect(calls).toHaveLength(0);
  });

  it("does not start a new card while another is still pending or during a cooldown", async () => {
    const env = makeEnv();
    const items = [{ key: KEY, channel: "C0CD6SFCFS8", ts: "1760000000.000100", queued_at: minutesAgo(20) }];
    env.STATE.data.set("pending:2026-10-18/busy", "{}");
    let calls = withQueue(items);
    await startNextAuto(env, fastPoll, NOW);
    expect(calls.some((c) => c.url.includes("instagram"))).toBe(false);

    env.STATE.data.delete("pending:2026-10-18/busy");
    env.STATE.data.set("ig_cooldown_until", String(Date.now() + 60_000));
    calls = withQueue(items);
    await startNextAuto(env, fastPoll, NOW);
    expect(calls).toHaveLength(0);
  });

  it("marks a failed auto post so the next run does not retry it, and offers the buttons", async () => {
    const env = makeEnv();
    const items = [{ key: KEY, channel: "C0CD6SFCFS8", ts: "1760000000.000100", queued_at: minutesAgo(20) }];
    const calls = withQueue(items, ["ERROR"]);
    await startNextAuto(env, fastPoll, NOW);
    expect(env.STATE.data.get(`card:${KEY}`)).toBe("failed");
    expect(slackUpdates(calls).at(-1).blocks.at(-1).block_id).toBe("semifeed_review");
    const next = withQueue(items);
    await startNextAuto(env, fastPoll, NOW);
    expect(next.some((c) => c.url.includes("instagram"))).toBe(false);
  });

  it("hands a slow container to processPending like an approved card", async () => {
    const env = makeEnv();
    const items = [{ key: KEY, channel: "C0CD6SFCFS8", ts: "1760000000.000100", queued_at: minutesAgo(20) }];
    withQueue(items, Array(100).fill("IN_PROGRESS"));
    await startNextAuto(env, fastPoll, NOW);
    expect(env.STATE.data.has(`pending:${KEY}`)).toBe(true);
    const later = withQueue(items, ["FINISHED"]);
    await processPending(env);
    expect(published(later)).toBe(1);
    expect(slackUpdates(later).at(-1).text).toContain("🤖 자동 게시");
  });
});

describe("serveMedia", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("re-serves the repo video as video/mp4 and passes Range through", async () => {
    const seen: { url: string; range: string | null }[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: string, init?: RequestInit) => {
      seen.push({ url: String(input), range: new Headers(init?.headers).get("Range") });
      return new Response("partial", { status: 206, headers: { "Content-Type": "application/octet-stream", "Content-Length": "7", "Content-Range": "bytes 0-6/100" } });
    }));
    const res = await serveMedia(makeEnv(), new Request("https://w.example/media/2026-12-23/24a98f7e9d-reel.mp4", { headers: { Range: "bytes=0-6" } }));
    expect(res.status).toBe(206);
    expect(res.headers.get("Content-Type")).toBe("video/mp4");
    expect(res.headers.get("Content-Range")).toBe("bytes 0-6/100");
    expect(seen).toEqual([{ url: "https://raw.example/cards/2026-12-23/24a98f7e9d-reel.mp4", range: "bytes=0-6" }]);
  });

  it("only serves well-formed media paths", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    for (const path of ["/media/../state/autopost.mp4", "/media/2026-12-23/x.jpg", "/other"]) {
      const res = await serveMedia(makeEnv(), new Request(`https://w.example${path}`));
      expect(res.headers.get("Content-Type")).not.toBe("video/mp4");
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe("cardBlocks", () => {
  it("drops review and status blocks", () => {
    const blocks = cardBlocks(payload("approve").message.blocks as never);
    expect(blocks.map((b) => b.block_id)).toEqual(["img", "cap"]);
  });
});
