// Consume structured node:test events. A log message is never test evidence.
const { pathToFileURL } = require('node:url')

function isTestAssertion(cause, file) {
  if (cause?.code !== 'ERR_ASSERTION' ||
      cause.message?.split(/\s+/)[0] !== process.env.ASSERT_MARKER) return false
  const first = cause.stack?.split('\n').find(line => /^\s+at /.test(line))
  if (!first) return false
  const frame = first.trim().replace(/:\d+:\d+\)?$/, '')
  return [file, pathToFileURL(file).href].some(path =>
    frame === 'at ' + path || frame.endsWith('(' + path))
}

module.exports = async function* (events) {
  for await (const { type, data } of events) {
    if (type !== 'test:pass' && type !== 'test:fail') continue
    const err = data.details?.error
    let state = 'invalid'
    if (data.file === process.env.TEST_PATH && data.name === process.env.CASE_NAME && data.nesting === 0 &&
        data.details?.type !== 'suite' && !data.skip && !data.todo) {
      if (type === 'test:pass') state = 'passed'
      else if (err?.failureType === 'testCodeFailure' &&
               isTestAssertion(err.cause, data.file)) {
        state = 'assertion'
      }
    }
    yield state + '\n'
  }
}
