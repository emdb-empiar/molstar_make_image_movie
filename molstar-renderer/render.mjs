#!/usr/bin/env node
import { readFile, writeFile, mkdir, mkdtemp, rm, rename } from 'node:fs/promises';
import { createReadStream } from 'node:fs';
import { createServer } from 'node:http';
import { randomUUID } from 'node:crypto';
import { createGunzip } from 'node:zlib';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { pipeline } from 'node:stream/promises';
import { chromium } from 'playwright';
import { build } from 'esbuild';

const here = dirname(fileURLToPath(import.meta.url));

export function encoderArgs(cfg, frames, output) {
    const common = ['-hide_banner', '-loglevel', 'error', '-y', '-framerate', String(cfg.fps), '-i', join(frames, '%06d.png'), '-frames:v', String(cfg.frames)];
    if (cfg.movieFormat === 'apng') return [...common, '-plays', '0', '-f', 'apng', output];
    if (cfg.movieFormat === 'avi') return [...common, '-c:v', 'mjpeg', '-q:v', '1', '-pix_fmt', 'yuvj444p', output];
    // yuv444p preserves the original odd width (513px) of the web profiles.
    return [...common, '-c:v', 'libx264', '-crf', '18', '-pix_fmt', cfg.width % 2 || cfg.height % 2 ? 'yuv444p' : 'yuv420p', '-movflags', '+faststart', output];
}

function validate(cfg) {
    if (cfg.version !== 1) throw new Error('Unsupported scene version.');
    for (const k of ['width', 'height', 'supersample', 'frames', 'fps', 'timeout']) {
        if (!Number.isSafeInteger(cfg[k]) || cfg[k] < 1) throw new Error(`Invalid ${k} in scene.`);
    }
    if (!Number.isFinite(cfg.contour)) throw new Error('Invalid contour.');
    if (cfg.framing !== undefined && !['auto', 'sphere'].includes(cfg.framing)) throw new Error('Invalid framing mode.');
    if (cfg.framePadding !== undefined && (!Number.isFinite(cfg.framePadding) || cfg.framePadding < 0 || cfg.framePadding >= 0.5)) throw new Error('Invalid frame padding.');
    if (cfg.transparentMap !== undefined && (!Number.isFinite(cfg.transparentMap) || cfg.transparentMap < 0 || cfg.transparentMap > 1)) throw new Error('Invalid map transparency (expected 0 to 1).');
    if (cfg.imageScale != null && !['box', 'molecule'].includes(cfg.imageScale)) throw new Error('Invalid image scale (expected box or molecule).');
    if (cfg.imageScaleTurns != null && (!Array.isArray(cfg.imageScaleTurns) || !cfg.imageScaleTurns.length || cfg.imageScaleTurns.some(turns => !Array.isArray(turns) || !turns.length || turns.some(turn => !Array.isArray(turn) || turn.length !== 2 || !['x', 'y', 'z'].includes(turn[0]) || !Number.isFinite(turn[1]))))) throw new Error('Invalid image scale orientations.');
    if (cfg.projection != null && !['orthographic', 'perspective'].includes(cfg.projection)) throw new Error('Invalid camera projection.');
    if (cfg.mapBoxOutline != null && !['ivory', 'dark-grey'].includes(cfg.mapBoxOutline)) throw new Error('Invalid map-box outline colour.');
    if (!['image', 'movie'].includes(cfg.kind)) throw new Error('Invalid scene kind.');
    if (!['h264', 'mov', 'avi', 'apng'].includes(cfg.movieFormat)) throw new Error('Invalid movie format.');
}

async function main() {
    if (Number(process.versions.node.split('.')[0]) < 22) throw new Error('Node.js 22 or newer is required. Use --node /path/to/node.');
    if (!process.argv[2]) throw new Error('Usage: node molstar-renderer/render.mjs SCENE.json [--session | --serve | --open-browser]');
    const cfg = JSON.parse(await readFile(resolve(process.argv[2]), 'utf8'));
    validate(cfg);
    const openBrowser = process.argv.includes('--open-browser');
    const serve = process.argv.includes('--serve') || openBrowser;
    const session = cfg.sessionOnly || process.argv.includes('--session') || serve;
    if (!session && cfg.kind === 'movie') {
        const probe = spawn(cfg.ffmpeg || 'ffmpeg', ['-version'], { stdio: 'ignore' });
        const [code] = await once(probe, 'exit');
        if (code !== 0) throw new Error('FFmpeg is unavailable. Install it or pass --ffmpeg /path/to/ffmpeg.');
    }
    const bundle = await build({ entryPoints: [join(here, 'viewer.js')], bundle: true, write: false,
        format: 'iife', platform: 'browser', target: 'chrome120', define: { 'process.env.NODE_ENV': '"production"' } });
    const token = randomUUID();
    const html = `<!doctype html><meta charset="utf-8"><title>EMDB Mol* scene</title>
        <style>html,body,#viewer{margin:0;width:100%;height:100%;overflow:hidden}#viewer{position:relative}
        #label{position:absolute;bottom:18px;right:18px;color:white;font:18px sans-serif;pointer-events:none;text-shadow:0 1px 2px black}
        #error{position:absolute;top:0;white-space:pre-wrap;color:red;background:white}</style>
        <div id="viewer"></div><div id="label"></div><div id="error"></div><script src="bundle.js"></script>`;
    const server = createServer(async (req, res) => {
        try {
            const routes = { [`/${token}/`]: ['text/html', html], [`/${token}/bundle.js`]: ['text/javascript', bundle.outputFiles[0].contents],
                [`/${token}/scene`]: ['application/json', JSON.stringify(cfg)] };
            if (routes[req.url]) {
                const [type, data] = routes[req.url]; res.setHeader('Content-Type', type); res.end(data); return;
            }
            const file = req.url === `/${token}/map` ? cfg.mrc : req.url === `/${token}/model` ? cfg.model : null;
            if (!file) { res.writeHead(404); res.end(); return; }
            res.setHeader('Content-Type', 'application/octet-stream');
            if (/\.gz$/i.test(file)) await pipeline(createReadStream(file), createGunzip(), res);
            else await pipeline(createReadStream(file), res);
        } catch (e) { if (!res.headersSent) res.writeHead(500); res.end(String(e)); }
    });
    server.listen(0, '127.0.0.1'); await once(server, 'listening');
    const url = `http://127.0.0.1:${server.address().port}/${token}/`;
    let browser, temporary;
    const shutdown = () => { browser?.close().catch(() => {}); server.close(); };
    process.once('SIGTERM', shutdown); process.once('SIGINT', shutdown);
    try {
        if (serve) {
            console.log(`Interactive scene: ${url}\nOpen locally, or use SSH port forwarding. Ctrl-C stops the server.`);
            if (openBrowser) {
                const command = process.platform === 'darwin' ? 'open' : process.platform === 'win32' ? 'rundll32' : 'xdg-open';
                const args = process.platform === 'win32' ? ['url.dll,FileProtocolHandler', url] : [url];
                try {
                    const opener = spawn(command, args, { stdio: 'ignore' });
                    const [code] = await once(opener, 'exit');
                    if (code !== 0) throw new Error(`${command} exited with code ${code}`);
                } catch (error) {
                    console.error(`Could not open the default browser: ${error.message}. Open the URL above manually.`);
                }
            }
            await once(server, 'close'); return;
        }
        const flags = [];
        if (!cfg.hardware) flags.push('--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader');
        if (cfg.noSandbox) flags.push('--no-sandbox');
        browser = await chromium.launch({ headless: !session && !cfg.noExit, executablePath: cfg.browser || undefined,
            chromiumSandbox: !cfg.noSandbox, args: flags });
        const page = await browser.newPage({ viewport: { width: cfg.width, height: cfg.height }, deviceScaleFactor: 1 });
        page.setDefaultTimeout(cfg.timeout * 1000);
        page.on('pageerror', e => console.error('Browser:', e.message));
        await page.goto(url);
        await page.waitForFunction(() => !!window.emdbReady);
        const diagnostics = await Promise.race([
            page.evaluate(() => window.emdbReady),
            new Promise((_, reject) => { const timer = setTimeout(() => reject(new Error('Scene load timeout')), cfg.timeout * 1000); timer.unref(); }),
        ]);
        console.log('Mol* scene ready:', JSON.stringify(diagnostics));
        if (!session) {
            await mkdir(dirname(cfg.output), { recursive: true });
            temporary = await mkdtemp(join(dirname(cfg.output), '.molstar-'));
            if (cfg.kind === 'image') {
                const png = await page.evaluate(() => window.emdbFrame(0));
                const staged = join(temporary, 'image.png');
                await writeFile(staged, Buffer.from(png, 'base64')); await rename(staged, cfg.output);
            } else {
                // Disk-backed frames avoid keeping an entire publication movie in RAM.
                for (let i = 0; i < cfg.frames; i++) {
                    const png = await page.evaluate(angle => window.emdbFrame(angle), i * 360 / cfg.frames);
                    await writeFile(join(temporary, `${String(i).padStart(6, '0')}.png`), Buffer.from(png, 'base64'));
                    if (i % 30 === 0 || i === cfg.frames - 1) console.log(`Frame ${i + 1}/${cfg.frames}`);
                }
                const staged = join(temporary, 'movie' + cfg.output.slice(cfg.output.lastIndexOf('.')));
                const encoder = spawn(cfg.ffmpeg || 'ffmpeg', encoderArgs(cfg, temporary, staged), { stdio: 'inherit' });
                const [code] = await once(encoder, 'exit');
                if (code !== 0) throw new Error(`FFmpeg failed (${code}); check codec support and disk space.`);
                await rename(staged, cfg.output);
            }
        }
        if (session || cfg.noExit) {
            console.log('Interactive scene open. Close the browser to finish.');
            await once(browser, 'disconnected');
        }
    } finally {
        await browser?.close(); server.close();
        if (temporary) await rm(temporary, { recursive: true, force: true });
        process.removeListener('SIGTERM', shutdown); process.removeListener('SIGINT', shutdown);
    }
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
    main().catch(error => { console.error(`Mol* render failed: ${error.message}`); process.exitCode = 1; });
}
