// frontend/src/stores/navigationStore.ts
// Navegação modular das 6 áreas do Atlas Explorer (EP-13 / Seção 11)

import { defineStore } from 'pinia'
import { ref } from 'vue'

export type ExplorerSection =
  | 'overview'
  | 'map'
  | 'catalog'
  | 'analytics'
  | 'intelligence'
  | 'governance'

export interface ExplorerNavItem {
  id: ExplorerSection
  label: string
  shortLabel: string
  description: string
}

export const EXPLORER_SECTIONS: ExplorerNavItem[] = [
  { id: 'overview', label: 'Visão Geral', shortLabel: 'Início', description: 'Indicadores gerais e atividade da plataforma' },
  { id: 'map', label: 'Mapa Territorial', shortLabel: 'Mapa', description: 'Exploração cartográfica 2D/3D (MapLibre GL)' },
  { id: 'catalog', label: 'Explorador de Dados', shortLabel: 'Dados', description: 'Catálogo, contratos, versões e proveniência' },
  { id: 'analytics', label: 'Analytics Studio', shortLabel: 'Analytics', description: 'Indicadores, séries históricas e comparação municipal' },
  { id: 'intelligence', label: 'Atlas Intelligence', shortLabel: 'IA', description: 'Assistente territorial investigativo com OpenAI' },
  { id: 'governance', label: 'Governança', shortLabel: 'Gov', description: 'Pipelines, qualidade de dados e consumo de IA' },
]

const VALID_IDS = new Set<string>(EXPLORER_SECTIONS.map((s) => s.id))

function readInitialSection(): ExplorerSection {
  if (typeof window !== 'undefined') {
    const raw = window.location.hash.replace(/^#\/?/, '').trim()
    if (VALID_IDS.has(raw)) {
      return raw as ExplorerSection
    }
  }
  return 'map'
}

export const useNavigationStore = defineStore('navigation', () => {
  const activeSection = ref<ExplorerSection>(readInitialSection())

  function navigateTo(section: ExplorerSection) {
    if (!VALID_IDS.has(section)) return
    activeSection.value = section
    if (typeof window !== 'undefined') {
      window.location.hash = `#/${section}`
    }
  }

  return {
    activeSection,
    sections: EXPLORER_SECTIONS,
    navigateTo,
  }
})
