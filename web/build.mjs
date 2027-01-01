import { build } from "esbuild";
import { writeFile, readFile } from "node:fs/promises";
import { gzipSync } from "node:zlib";
import { dirname, join, resolve } from "node:path";

const root = resolve("../roomcenter/static");
const result = await build({
  entryPoints: { app: "src/main.tsx", style: "src/style.css" },
  outdir: root,
  bundle: true,
  write: false,
  metafile: true,
  jsx: "automatic",
  minify: true,
  charset: "utf8",
  target: ["chrome111", "firefox115", "safari16.4"],
  define: { "process.env.NODE_ENV": '"production"' },
  legalComments: "inline",
  logLevel: "warning",
});
const inputs = new Set();
for (const [file, output] of Object.entries(result.metafile.outputs)) {
  if (output.imports.some((i) => !i.path.startsWith("data:image/")))
    throw new Error("External asset in " + file);
  for (const [input, value] of Object.entries(output.inputs)) {
    if (value.bytesInOutput && input.includes("node_modules/"))
      inputs.add(input);
  }
}
const packages = new Set();
for (const input of inputs) {
  const prefix = input.slice(0, input.lastIndexOf("node_modules/") + 13);
  const fields = input.slice(prefix.length).split("/");
  packages.add(
    prefix + fields.slice(0, fields[0].startsWith("@") ? 2 : 1).join("/"),
  );
}
const notices = [];
for (const folder of [...packages].sort()) {
  const info = JSON.parse(await readFile(join(folder, "package.json"), "utf8"));
  const texts = [];
  for (const candidate of [
    "LICENSE",
    "LICENSE.md",
    "LICENSE.txt",
    "license",
    "license.md",
    "LICENSE-MIT",
    "LICENSE-MIT.txt",
    "THIRD_PARTY_NOTICES.md",
  ]) {
    const text = await readFile(join(folder, candidate), "utf8").catch(
      () => null,
    );
    if (text && !texts.includes(text)) texts.push(text);
  }
  if (info.name === "@stylexjs/stylex" && !texts.length)
    texts.push(await readFile("licenses/stylex.txt", "utf8"));
  if (!texts.length) throw new Error("No license found for " + info.name);
  notices.push(
    [info.name + " " + info.version + " — " + info.license, ...texts].join(
      "\n",
    ),
  );
}
await writeFile(
  join(root, "notices.txt"),
  notices.join("\n\n------------------------\n\n"),
);
for (const { path, contents } of result.outputFiles) {
  if (
    dirname(path) !== root ||
    !["app.js", "style.css"].includes(path.split("/").pop())
  )
    throw new Error(path);
  const compressed = gzipSync(contents, { level: 9 });
  await writeFile(path, contents);
  await writeFile(path + ".gz", compressed);
  console.log(
    path.split("/").pop(),
    Math.round(contents.length / 1024) + " KiB",
    Math.round(compressed.length / 1024) + " KiB gzip",
  );
}
