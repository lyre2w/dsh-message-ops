import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { runInNewContext } from 'node:vm'

// Exercise closure helpers without adding a new production export or loader dependency.
let projection
const marker = "return { apply, inject: ['slots'] }"
const source = readFileSync(new URL('../src/merged/manager/client.js', import.meta.url), 'utf8')
assert.equal(source.split(marker).length, 2)
runInNewContext(source.replace(marker, 'return { buildGroups, arrangeRows, projectGroup, pageOf }'), {
  window: { __ModuleLoader__: { load: ({ factory }) => { projection = factory(() => ({})) } } },
})
const { buildGroups, arrangeRows, projectGroup, pageOf } = projection
const row = (id, extra) => ({ id: `session-${id}`, title: id, cwd: '/test', ...extra })
const child = (id, parentId, extra) => row(id, { origin: 'subagent', parentId, ...extra })
const project = (rows, { open = [], wanted = '', tab = 'all', view = 'workspace' } = {}) =>
  Array.from(buildGroups(rows, tab, view), (group) => ({ key: group.key,
    ...projectGroup(arrangeRows(group, new Map()), new Set(open), wanted) }))
const ids = (groups) => groups.flatMap((group) => Array.from(group.entries, ({ record }) => record.id))

test('empty input and archived filtering do not create phantom rows or pages', () => {
  assert.deepEqual(project([]), [])
  assert.equal(pageOf([], 0).length, 0)
  const rows = [row('parent'), child('archived', 'parent', { archived: true })]
  assert.deepEqual(ids(project(rows)), ['parent'])
  assert.deepEqual(ids(project(rows, { tab: 'archived' })), ['archived'])
})

test('normalizes ancestry, preserves orphan/fork roots, exposes direct children one level at a time', () => {
  const rows = [row('parent'), child('child', 'parent'), child('leaf', 'session-child'),
    child('orphan', 'missing'), child('remote', 'parent', { cwd: '/other' }),
    row('fork', { parentId: 'parent', origin: 'side' })]
  assert.deepEqual(ids(project(rows)), ['parent', 'orphan', 'fork', 'remote'])
  assert.deepEqual(ids(project(rows, { open: ['parent'] })), ['parent', 'child', 'orphan', 'fork', 'remote'])
  assert.deepEqual(ids(project(rows, { open: ['parent', 'child'], view: 'flat' })), ['parent', 'child', 'leaf', 'remote', 'orphan', 'fork'])
})

test('search opens only matching paths and never promotes non-matching ancestors to a bulk target', () => {
  const rows = [row('parent'), child('child', 'parent'), child('needle', 'child'), child('other', 'parent')]
  const result = project(rows, { wanted: 'session-needle' })
  assert.deepEqual(ids(result), ['parent', 'child', 'needle'])
  assert.equal(result[0].count, 1)
  assert.deepEqual(Array.from(result[0].entries, (entry) => [entry.depth, entry.context, entry.treeOpen]),
    [[0, true, true], [1, true, true], [2, false, false]])
  assert.deepEqual(ids(project(rows)), ['parent'])
})

test('one page budget across workspace boundaries, including last partial/exact pages', () => {
  const rows = Array.from({ length: 201 }, (_, i) => row(String(i), { cwd: i < 75 ? '/a' : '/b' }))
  const groups = project(rows)
  assert.deepEqual(Array.from(pageOf(groups, 0), (group) => group.entries.length), [75, 25])
  assert.equal(ids(Array.from(pageOf(groups, 100))).length, 100)
  assert.deepEqual(ids(Array.from(pageOf(groups, 200))), ['200'])
  assert.equal(pageOf(project(rows.slice(0, 200)), 200).length, 0)
})

test('deep or cyclic lineage does not overflow the stack or lose records', () => {
  const rows = Array.from({ length: 3000 }, (_, i) => child(String(i), String((i + 2999) % 3000)))
  const groups = project(rows, { wanted: 'session-' })
  assert.equal(groups[0].count, 3000)
  assert.equal(new Set(ids(groups)).size, 3000)
  assert.equal(groups[0].entries.at(-1).depth, 2999)
})
