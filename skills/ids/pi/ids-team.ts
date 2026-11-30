// pi extension: ids teammates in the background. The lead starts investigators, the verifier or the reader as pi RPC
// child processes and stays free to talk with the user. A teammate's reply arrives in the lead's session when it settles.
// Investigators and verifiers run without built-in tools: only the ids MCP tools (and codemode, which calls only those).
import { createWriteStream, existsSync, mkdirSync, readFileSync, realpathSync, type WriteStream } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { StringEnum } from "@earendil-works/pi-ai";
import { type ExtensionAPI, RpcClient } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";

const ROOT = resolve(dirname(realpathSync(fileURLToPath(import.meta.url))), "..", "..", "..");
const ROLES: Record<string, { agent: string; model: string; args: string[] }> = JSON.parse(
	readFileSync(join(ROOT, "agents", "roles.json"), "utf8"),
);
const ROLE_NAMES = Object.keys(ROLES) as [string, ...string[]];
const NAME = /^[a-z0-9][a-z0-9-]{0,30}$/;

type Mate = {
	name: string; role: string; work: string; task: string; client: RpcClient; log: WriteStream;
	status: "running" | "done" | "failed" | "stopped"; reply: string; cost: number; tools: number;
	lastTool: string | null; started: number;
};

const team = new Map<string, Mate>();

function instructions(role: string): string {
	return readFileSync(join(ROOT, "agents", ROLES[role].agent), "utf8").split("---").slice(2).join("---").trim();
}

function text(content: string) {
	return { content: [{ type: "text" as const, text: content }], details: {} };
}

function summary(mate: Mate) {
	return { name: mate.name, role: mate.role, status: mate.status, minutes: +((Date.now() - mate.started) / 60000).toFixed(1),
		cost_usd: +mate.cost.toFixed(4), tool_calls: mate.tools, last_tool: mate.lastTool };
}

function settle(pi: ExtensionAPI, mate: Mate, status: Mate["status"], note = "") {
	if (mate.status !== "running") return;
	mate.status = status;
	mate.log.end();
	void mate.client.stop();
	const head = `Teammate ${mate.name} (${mate.role}) ${status} after ${summary(mate).minutes} min, ` +
		`${mate.tools} tool calls, US$${mate.cost.toFixed(2)}.`;
	pi.sendMessage({ customType: "ids-team", content: `${head}${note}\n\n${mate.reply || "(no reply)"}`, display: true,
		details: summary(mate) }, { triggerTurn: true, deliverAs: "followUp" });
}

async function launch(pi: ExtensionAPI, work: string, role: string, name: string, task: string): Promise<Mate> {
	const spec = ROLES[role];
	const system = `${instructions(role)}\n\nYour name is ${name}: sign every ledger record with it. The work dir is ` +
		`${work}. In this harness the tools are named mcp__ids__ids_help, mcp__ids__ids_run, mcp__ids__ids_file and mcp__ids__ledger.`;
	const client = new RpcClient({ cliPath: process.argv[1], cwd: work, env: process.env as Record<string, string>,
		args: ["--no-session", "-ns", "-np", "-nc", ...spec.args, "--model", spec.model, "--system-prompt", system] });
	mkdirSync(join(work, "team"), { recursive: true });
	const mate: Mate = { name, role, work, task, client, log: createWriteStream(join(work, "team", `${name}.jsonl`)),
		status: "running", reply: "", cost: 0, tools: 0, lastTool: null, started: Date.now() };
	team.set(name, mate);
	client.onEvent((event: any) => {
		mate.log.write(`${JSON.stringify(event)}\n`);
		if (event.type === "tool_execution_start") {
			mate.tools += 1;
			mate.lastTool = event.toolName;
		} else if (event.type === "message_end" && event.message?.role === "assistant") {
			mate.cost += event.message.usage?.cost?.total ?? 0;
			const said = (event.message.content ?? []).filter((p: any) => p.type === "text").map((p: any) => p.text).join("");
			if (said.trim()) mate.reply = said.trim();
		} else if (event.type === "agent_settled") {
			settle(pi, mate, event.aborted ? "stopped" : "done");
		}
	});
	try {
		await client.start();
		await client.prompt(task);
	} catch (error) {
		settle(pi, mate, "failed", ` Error: ${error instanceof Error ? error.message : String(error)}. ${client.getStderr().slice(-500)}`);
	}
	return mate;
}

export default function (pi: ExtensionAPI) {
	pi.registerTool({
		name: "team_start",
		label: "Start teammates",
		description: "Start ids teammates in the background: investigator (Sonnet), verifier (Opus) or reader (Haiku). " +
			"Returns at once. Each reply arrives later as a message in this session. Give each a unique name (inv-1, ver-1).",
		parameters: Type.Object({
			work: Type.String({ description: "investigation folder (holds ledger.json)" }),
			jobs: Type.Array(Type.Object({
				role: StringEnum(ROLE_NAMES),
				name: Type.String({ description: "unique lowercase name, never reused" }),
				task: Type.String({ description: "unit ids, what is known, what to answer" }),
			}), { minItems: 1 }),
		}),
		async execute(_id, params, _signal, _onUpdate, ctx) {
			const work = resolve(ctx.cwd, params.work);
			if (!existsSync(join(work, "ledger.json"))) return text(`refused: ${work} has no ledger.json`);
			const bad = params.jobs.filter((j) => !NAME.test(j.name) || team.has(j.name));
			if (bad.length) return text(`refused: names must be new and match ${NAME}: ${bad.map((j) => j.name).join(", ")}`);
			const mates = await Promise.all(params.jobs.map((j) => launch(pi, work, j.role, j.name, j.task)));
			return text(`started: ${mates.map((m) => `${m.name} (${m.role}, ${m.status})`).join(", ")}. ` +
				"Their replies will arrive as messages; keep working or talk with the user meanwhile.");
		},
	});

	pi.registerTool({
		name: "team_steer",
		label: "Steer a teammate",
		description: "Send a running ids teammate a new instruction. It reads it after its current tool calls finish.",
		parameters: Type.Object({ name: Type.String(), message: Type.String() }),
		async execute(_id, params) {
			const mate = team.get(params.name);
			if (!mate || mate.status !== "running") return text(`refused: ${params.name} is not running; start a new job`);
			await mate.client.steer(params.message);
			return text(`sent to ${params.name}`);
		},
	});

	pi.registerTool({
		name: "team_status",
		label: "Team status",
		description: "List ids teammates: status, minutes, cost, tool calls and the last tool each used.",
		parameters: Type.Object({}),
		async execute() {
			return text(JSON.stringify([...team.values()].map(summary), null, 1));
		},
	});

	pi.registerTool({
		name: "team_stop",
		label: "Stop a teammate",
		description: "Stop a running ids teammate. Its reply so far arrives as a message.",
		parameters: Type.Object({ name: Type.String() }),
		async execute(_id, params) {
			const mate = team.get(params.name);
			if (!mate || mate.status !== "running") return text(`${params.name} is not running`);
			await mate.client.abort();
			settle(pi, mate, "stopped");
			return text(`stopped ${params.name}`);
		},
	});

	pi.on("session_shutdown", async () => {
		await Promise.all([...team.values()].filter((m) => m.status === "running").map((m) => m.client.stop()));
	});
}
