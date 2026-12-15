// Load only the two selected modules from the temporary project.
const { writeFileSync } = require('node:fs')
const { pathToFileURL } = require('node:url')

async function run() {
  const [target, oracle, history, report] = process.argv.slice(2)
  const subject = await import(pathToFileURL(target).href)
  const { check } = await import(pathToFileURL(oracle).href)
  const value = await check(subject, JSON.parse(history))
  if (typeof value !== 'boolean') throw new TypeError('check must return a boolean')
  writeFileSync(report, value ? 'passed' : 'assertion', { flag: 'wx' })
}

run().catch(() => { process.exitCode = 2 })
