import { writeFileSync } from 'node:fs'

export const name = 'halcon-mcp-host-probe'
export const inject = ['tools']

export function apply(ctx) {
  const required = [
    'mcp__halcon__get_operator',
    'mcp__halcon-runtime__validate_hdevelop',
    'mcp__halcon-runtime__run_hdevelop',
  ]
  const report = { status: 'waiting', observations: [] }
  const save = () => writeFileSync(process.env.HALCON_DSH_PROBE_REPORT, JSON.stringify(report, null, 2))
  const unpack = (batch) => {
    const outcome = batch.results?.[0]?.result
    const body = outcome?.content?.find((entry) => entry.type === 'text')?.text ?? '{}'
    let data = {}
    try { data = JSON.parse(body) } catch { /* A non-JSON reply is a test failure. */ }
    return {
      isError: outcome?.isError,
      ok: data.ok === true,
      status: data.status,
      name: data.name,
      value: data.variables?.Smoke?.items?.[0],
      error: data.error?.code,
    }
  }
  const call = async (key, name, args) => {
    const result = await ctx.tools.execute({
      calls: [{ type: 'tool-call', id: 'dsh-host-probe-' + key, name, arguments: JSON.stringify(args) }],
      signal: new AbortController().signal,
    })
    report[key] = unpack(result)
    save()
  }
  let busy = false
  let attempts = 0
  const interval = setInterval(async () => {
    if (busy) return
    busy = true
    try {
      attempts += 1
      const names = ctx.tools.schemas().map((item) => item.name)
      const missing = required.filter((name) => !names.includes(name))
      report.observations.push({ attempt: attempts, missing })
      save()
      if (missing.length) {
        if (attempts >= 24) {
          report.status = 'failed'
          report.error = 'tools_not_discovered'
          save()
          clearInterval(interval)
        }
        return
      }
      report.status = 'running'
      save()
      await call('knowledge', required[0], { name: 'threshold' })
      const script = process.env.HALCON_DSH_PROBE_HDEV
      await call('validate', required[1], { path: script })
      await call('run', required[2], { path: script, outputs: ['Smoke'] })
      report.status = (
        report.knowledge?.ok && !report.knowledge.isError && report.knowledge.name === 'threshold'
        && report.validate?.ok && !report.validate.isError
        && report.run?.ok && !report.run.isError && report.run.value === 42
      ) ? 'passed' : 'failed'
      save()
      clearInterval(interval)
    } catch (err) {
      report.status = 'failed'
      report.error = String(err?.message ?? err)
      save()
      clearInterval(interval)
    } finally {
      busy = false
    }
  }, 1500)
}
