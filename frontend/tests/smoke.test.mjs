import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { createInterface } from 'node:readline'
import test from 'node:test'

test('Nitro serves the Russian home page without client JavaScript', { timeout: 15000 }, async (t) => {
  const server = spawn(process.execPath, ['.output/server/index.mjs'], {
    env: { ...process.env, NITRO_HOST: '127.0.0.1', NITRO_PORT: '0' },
    stdio: ['ignore', 'pipe', 'inherit'],
  })
  t.after(() => server.kill())

  for await (const line of createInterface({ input: server.stdout })) {
    const url = line.match(/^Listening on (http:\/\/127\.0\.0\.1:\d+)/)?.[1]
    if (!url) continue

    const response = await fetch(url)
    assert.equal(response.status, 200)
    const html = await response.text()
    assert.match(html, /<html[^>]*lang="ru"/)
    assert.match(html, /<header[^>]*>[^]*RoomAI[^]*<\/header>/)
    assert.match(html, /<main[^>]*>[^]*<h1\b/)
    return
  }
  assert.fail('Nitro exited before serving requests')
})
