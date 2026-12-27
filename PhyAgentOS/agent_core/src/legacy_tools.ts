/** Temporary compatibility surface for installed Skills written for the Python Agent. */
import { glob, open, readFile } from "node:fs/promises";
import { Type } from "typebox";
import {
	createBashToolDefinition,
	createEditToolDefinition,
	createFindToolDefinition,
	createLsToolDefinition,
	createWriteToolDefinition,
	type ToolDefinition,
} from "@paos/agent-core/runtime/coding-agent";
import { pathExists, resolveReadPathAsync, resolveToCwd } from "./runtime/coding-agent/core/tools/path-utils.ts";

const aliases = new Map([
	["read_file", "read"],
	["write_file", "write"],
	["edit_file", "edit"],
	["list_dir", "ls"],
	["exec", "bash"],
]);

export function localToolTarget(name: string): string {
	return aliases.get(name) ?? name;
}

const readParams = Type.Object({
	path: Type.String(),
	offset: Type.Optional(Type.Integer({ minimum: 1 })),
	limit: Type.Optional(Type.Integer({ minimum: 1 })),
});
const editParams = Type.Object({
	path: Type.String(),
	old_text: Type.String({ minLength: 1 }),
	new_text: Type.String(),
	replace_all: Type.Optional(Type.Boolean()),
});
const listParams = Type.Object({
	path: Type.String(),
	recursive: Type.Optional(Type.Boolean()),
	max_entries: Type.Optional(Type.Integer({ minimum: 1 })),
});
const execParams = Type.Object({
	command: Type.String(),
	working_dir: Type.Optional(Type.String()),
	timeout: Type.Optional(Type.Integer({ minimum: 1, maximum: 600 })),
});

function alias(name: string) {
	return { name, label: name, description: "Legacy Skill alias for " + localToolTarget(name) + "." };
}

// The caller wraps all definitions in the same Host authorization and audit path.
export function legacyToolDefinitions(cwd: string) {
	const read: ToolDefinition<typeof readParams> = {
		...alias("read_file"),
		description: "Read numbered text lines, up to 128,000 characters. Use 1-based offset and limit to paginate.",
		parameters: readParams,
		async execute(_id, { path, offset = 1, limit = 2000 }, signal, _update, ctx) {
			const file = await open(await resolveReadPathAsync(path, ctx?.cwd || cwd), "r");
			const lines: string[] = [];
			let total = 0;
			let remaining = 128_000;
			try {
				if (!(await file.stat()).isFile()) throw new Error("Expected a regular text file");
				// Keep complete lines only. Count Unicode characters like the Python tool.
				for await (const line of file.readLines({ encoding: "utf8", signal })) {
					signal?.throwIfAborted();
					total++;
					if (total < offset || lines.length >= limit || remaining <= 0) continue;
					const numbered = `${total}| ${line}`;
					const size = numbered.length > 2 * remaining ? remaining + 1 : Array.from(numbered).length;
					if (size > remaining) {
						if (!lines.length) throw new Error(`Line ${total} exceeds the 128,000 character read_file limit. Extract the required fields with bash.`);
						remaining = 0;
						continue;
					}
					lines.push(numbered);
					remaining -= size + 1;
				}
				signal?.throwIfAborted();
			} finally {
				await file.close();
			}
			if (total && offset > total) throw new Error(`offset ${offset} is beyond end of file (${total} lines)`);
			const end = offset + lines.length - 1;
			const note = end < total
				? `(Showing lines ${offset}-${end} of ${total}. Use offset=${end + 1} to continue.)`
				: `(End of file — ${total} lines total)`;
			const text = total ? lines.join("\n") + "\n\n" + note : `(Empty file: ${path})`;
			return { content: [{ type: "text", text }], details: { total, offset } };
		},
	};
	const edit = createEditToolDefinition(cwd);
	const editFile: ToolDefinition<typeof editParams> = {
		...alias("edit_file"),
		parameters: editParams,
		async execute(id, args, signal, update, ctx) {
			let oldText = args.old_text;
			let newText = args.new_text;
			if (args.replace_all) {
				const path = resolveToCwd(args.path, ctx?.cwd || cwd);
				const text = (await readFile(path, { encoding: "utf8", signal })).replace(/^\uFEFF/, "").replaceAll("\r\n", "\n");
				const needle = oldText.replaceAll("\r\n", "\n");
				if (!needle || !text.includes(needle)) throw new Error("old_text was not found");
				// Submit one exact edit so the native editor still verifies the original.
				oldText = text;
				newText = text.split(needle).join(newText);
			}
			return edit.execute(id, { path: args.path, edits: [{ oldText, newText }] }, signal, update, ctx);
		},
	};
	const listDir: ToolDefinition<typeof listParams> = {
		...alias("list_dir"),
		parameters: listParams,
		async execute(id, args, signal, update, ctx) {
			const options = { path: args.path, limit: args.max_entries ?? 200 };
			if (args.recursive) {
				// Legacy list_dir must also work offline without the optional fd binary.
				const find = createFindToolDefinition(cwd, {
					operations: {
						exists: pathExists,
						async glob(pattern, root, { ignore, limit }) {
							const entries: string[] = [];
							for await (const entry of glob(pattern, { cwd: root, exclude: ignore })) {
								signal?.throwIfAborted();
								entries.push(entry);
								if (entries.length >= limit) break;
							}
							return entries;
						},
					},
				});
				return find.execute(id, { ...options, pattern: "**/*" }, signal, update, ctx);
			}
			return createLsToolDefinition(cwd).execute(id, options, signal, update, ctx);
		},
	};
	const exec: ToolDefinition<typeof execParams> = {
		...alias("exec"),
		parameters: execParams,
		async execute(id, args, signal, update, ctx) {
			const dir = args.working_dir;
			const bash = createBashToolDefinition(cwd, {
				spawnHook: (context) => dir ? { ...context, cwd: resolveToCwd(dir, context.cwd) } : context,
			});
			return bash.execute(id, { command: args.command, timeout: args.timeout ?? 60 }, signal, update, ctx);
		},
	};
	return [
		read,
		{ ...createWriteToolDefinition(cwd), ...alias("write_file") },
		editFile, listDir, exec,
	];
}
