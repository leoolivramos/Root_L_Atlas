<template>
  <section class="intelligence-page">
    <header class="chat-header">
      <div>
        <h1>Atlas Intelligence</h1>
        <p>Assistente analítico conectado às 14 ferramentas oficiais do RootL Atlas via OpenAI Responses API.</p>
      </div>
      <button class="btn-secondary" @click="startNewConversation">Nova Conversa</button>
    </header>

    <div class="suggested-row">
      <button
        v-for="q in suggestedQuestions"
        :key="q"
        class="chip-btn"
        :disabled="loading"
        @click="sendQuestion(q)"
      >
        {{ q }}
      </button>
    </div>

    <div class="chat-stream">
      <div v-if="!messages.length" class="welcome-box">
        <strong>Pergunte sobre território, educação, saúde, malha viária ou linhagem de dados.</strong>
        <p>Toda resposta numérica é executada via ferramentas determinísticas, com fontes e limitações explícitas.</p>
      </div>

      <article v-for="(msg, idx) in messages" :key="idx" class="msg-card" :class="msg.role">
        <div class="msg-head">
          <strong>{{ msg.role === 'user' ? 'Você' : 'Atlas Intelligence' }}</strong>
          <span v-if="msg.evidenceVerified !== undefined" class="verify-badge" :class="{ warn: !msg.evidenceVerified }">
            {{ msg.evidenceVerified ? 'Evidência verificada' : 'Sem evidência de ferramenta' }}
          </span>
        </div>

        <p class="msg-text">{{ msg.text }}</p>

        <div v-if="msg.structured?.result" class="structured-box">
          <strong>Resultado estruturado</strong>
          <pre>{{ JSON.stringify(msg.structured.result, null, 2) }}</pre>
        </div>

        <div v-if="msg.structured?.sources?.length || msg.structured?.reference_period" class="meta-line">
          <span v-if="msg.structured.reference_period">Período: <strong>{{ msg.structured.reference_period }}</strong></span>
          <span v-if="msg.structured.sources?.length">Fontes: {{ msg.structured.sources.join(' · ') }}</span>
        </div>

        <ul v-if="msg.structured?.limitations?.length" class="limitations-box">
          <li v-for="(lim, i) in msg.structured.limitations" :key="i">{{ lim }}</li>
        </ul>

        <div v-if="msg.role === 'assistant' && msg.messageId" class="msg-footer">
          <span class="usage-meta" v-if="msg.usage">
            {{ msg.usage.model }} · {{ msg.usage.total_tokens }} tokens · US$ {{ msg.usage.estimated_cost_usd.toFixed(5) }} · {{ msg.usage.latency_ms }} ms
          </span>
          <div class="feedback-btns">
            <button @click="sendFeedback(msg.messageId, 1)" title="Resposta útil e correta">👍 Útil</button>
            <button @click="sendFeedback(msg.messageId, -1)" title="Reportar imprecisão">👎 Incorreta</button>
          </div>
        </div>
      </article>

      <div v-if="loading" class="loading-pill">Consultando ferramentas territoriais e OpenAI...</div>
      <div v-if="errorMsg" class="error-banner">{{ errorMsg }}</div>
    </div>

    <form class="chat-input-bar" @submit.prevent="sendQuestion(draft)">
      <input
        v-model="draft"
        type="text"
        placeholder="Ex: Compare escolas e leitos SUS entre Cuiabá, Várzea Grande e Rondonópolis..."
        :disabled="loading"
      />
      <button type="submit" class="btn-primary" :disabled="loading || draft.trim().length < 2">Enviar</button>
    </form>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { atlasApi, type AiMessageResponse, type AiStructuredResponse } from '@/services/atlasApi'

interface UiMessage {
  role: 'user' | 'assistant'
  text: string
  messageId?: string
  structured?: AiStructuredResponse
  evidenceVerified?: boolean
  usage?: AiMessageResponse['usage']
}

const conversationId = ref('')
const draft = ref('')
const loading = ref(false)
const errorMsg = ref('')
const messages = ref<UiMessage[]>([])

const suggestedQuestions = [
  'Quantas escolas em atividade existem em Cuiabá?',
  'Compare infraestrutura de saúde entre Cuiabá, Várzea Grande e Rondonópolis.',
  'Quais municípios de Mato Grosso têm menor cobertura proporcional de escolas?',
  'Qual a origem e metodologia do indicador sus_beds_per_10k_inhabitants?',
]

async function startNewConversation() {
  messages.value = []
  errorMsg.value = ''
  try {
    const res = await atlasApi.createAiConversation('Investigação Territorial MT')
    conversationId.value = res.conversation_id
  } catch {
    conversationId.value = crypto.randomUUID()
  }
}

async function sendQuestion(text: string) {
  const clean = text.trim()
  if (clean.length < 2 || loading.value) return
  if (!conversationId.value) await startNewConversation()

  messages.value.push({ role: 'user', text: clean })
  draft.value = ''
  loading.value = true
  errorMsg.value = ''

  try {
    const res = await atlasApi.sendAiMessage(conversationId.value, clean)
    messages.value.push({
      role: 'assistant',
      text: res.response.answer,
      messageId: res.message_id,
      structured: res.response,
      evidenceVerified: res.response.evidence_verified,
      usage: res.usage,
    })
  } catch (err: any) {
    errorMsg.value = err?.response?.data?.detail || 'Falha ao consultar o Atlas Intelligence. Verifique OPENAI_API_KEY no backend.'
  } finally {
    loading.value = false
  }
}

async function sendFeedback(messageId: string, rating: -1 | 1) {
  if (!conversationId.value) return
  try {
    await atlasApi.sendAiFeedback(conversationId.value, messageId, rating)
  } catch (err) {
    console.error(err)
  }
}

onMounted(startNewConversation)
</script>

<style scoped>
.intelligence-page {
  height: 100%; display: flex; flex-direction: column;
  padding: 5.25rem 2rem 1.25rem; max-width: 1040px; margin: 0 auto; gap: 0.9rem;
}
.chat-header { display: flex; justify-content: space-between; align-items: center; gap: 1rem; flex-wrap: wrap; }
.chat-header h1 { font-size: 1.45rem; }
.chat-header p { font-size: 0.85rem; color: #475569; }
.suggested-row { display: flex; gap: 0.5rem; flex-wrap: wrap; }
.chip-btn {
  background: #fff; border: 1px solid #cbd5e1; border-radius: 999px; padding: 0.35rem 0.8rem;
  font-size: 0.78rem; color: #1e293b; cursor: pointer;
}
.chip-btn:hover { border-color: #2563eb; color: #2563eb; }
.chat-stream { flex: 1; overflow-y: auto; display: flex; flex-direction: column; gap: 0.85rem; padding-right: 0.25rem; }
.welcome-box { background: #eff6ff; border: 1px solid #bfdbfe; border-radius: 14px; padding: 1.2rem; font-size: 0.88rem; color: #1e3a8a; }
.msg-card { background: #fff; border: 1px solid #e2e8f0; border-radius: 14px; padding: 1rem; display: flex; flex-direction: column; gap: 0.55rem; }
.msg-card.user { background: #f1f5f9; align-self: flex-end; max-width: 82%; }
.msg-head { display: flex; justify-content: space-between; align-items: center; font-size: 0.78rem; }
.verify-badge { background: #dcfce7; color: #166534; padding: 0.15rem 0.55rem; border-radius: 999px; font-weight: 700; font-size: 0.7rem; }
.verify-badge.warn { background: #fef3c7; color: #92400e; }
.msg-text { font-size: 0.9rem; line-height: 1.55; white-space: pre-wrap; }
.structured-box { background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 0.65rem; font-size: 0.76rem; }
.structured-box pre { overflow-x: auto; margin-top: 0.3rem; }
.meta-line { display: flex; gap: 1rem; flex-wrap: wrap; font-size: 0.76rem; color: #475569; }
.limitations-box { background: #fffbeb; border: 1px solid #fde68a; border-radius: 8px; padding: 0.55rem 1.2rem; font-size: 0.76rem; color: #92400e; }
.msg-footer { display: flex; justify-content: space-between; align-items: center; gap: 0.75rem; flex-wrap: wrap; border-top: 1px solid #f1f5f9; padding-top: 0.5rem; }
.usage-meta { font-size: 0.72rem; color: #64748b; }
.feedback-btns { display: flex; gap: 0.4rem; }
.feedback-btns button { background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 0.2rem 0.55rem; font-size: 0.74rem; cursor: pointer; }
.chat-input-bar { display: flex; gap: 0.6rem; }
.chat-input-bar input { flex: 1; padding: 0.7rem 1rem; border: 1px solid #cbd5e1; border-radius: 12px; font-size: 0.9rem; background: #fff; }
.btn-primary { background: #2563eb; color: #fff; border: none; border-radius: 12px; padding: 0.7rem 1.3rem; font-weight: 600; cursor: pointer; }
.btn-secondary { background: #fff; color: #0f172a; border: 1px solid #cbd5e1; border-radius: 10px; padding: 0.5rem 0.9rem; font-weight: 600; cursor: pointer; font-size: 0.82rem; }
.loading-pill { font-size: 0.82rem; color: #2563eb; font-weight: 600; }
.error-banner { background: #fef2f2; color: #b91c1c; border: 1px solid #fecaca; padding: 0.65rem 0.9rem; border-radius: 10px; font-size: 0.83rem; }
</style>
