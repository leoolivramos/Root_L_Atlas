import { describe, expect, it, beforeEach } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { EXPLORER_SECTIONS, useNavigationStore } from '../navigationStore'

describe('navigationStore (Atlas Explorer v2.0)', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  it('expõe exatamente as 6 áreas principais do Atlas Explorer', () => {
    const store = useNavigationStore()
    expect(EXPLORER_SECTIONS).toHaveLength(6)
    expect(store.sections.map((s) => s.id)).toEqual([
      'overview',
      'map',
      'catalog',
      'analytics',
      'intelligence',
      'governance',
    ])
  })

  it('navega corretamente entre seções', () => {
    const store = useNavigationStore()
    store.navigateTo('analytics')
    expect(store.activeSection).toBe('analytics')
    store.navigateTo('intelligence')
    expect(store.activeSection).toBe('intelligence')
  })
})
