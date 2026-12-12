<template>
  <div>
    <el-card>
      <template #header>
        <div style="font-size:16px;font-weight:bold">
          <span>AI智能助手</span>
        </div>
      </template>

      <div ref="listRef" style="
          height:480px;
          overflow:auto;
          padding:8px 4px;
          background-color:#fafafa;
          border-radius:6px;
        ">
        <div v-for="(item, index) in messages" :key="index" :style="{
          display: 'flex',
          justifyContent: item.role === 'user' ? 'flex-end' : 'flex-start',
          marginBottom: '12px'
        }">
          <div :style="{
            maxWidth: '70%',
            padding: '10px 12px',
            borderRadius: '8px',
            backgroundColor: item.role === 'user' ? '#409eff' : '#fff',
            color: item.role === 'user' ? '#fff' : '#333',
            lineHeight: '1.6',
            boxShadow: '0 1px 2px rgba(0,0,0,0.06)',
          }">
            <!-- 当前进行中的一句话，如【正在查询开放实验室...】 -->
            <div v-if="item.role === 'assistant' && item.status"
              style="margin-bottom: 6px; font-size: 12px; color: #909399">
              {{ item.status }}
            </div>
            <!-- 本轮已发生的过程列表，只展示不回传给后端 -->
            <div v-if="item.role === 'assistant' && item.steps?.length"
              style="margin-bottom: 8px; font-size: 12px; color: #909399; line-height: 1.5">
              <div v-for="(step, i) in item.steps" :key="i">· {{ step }}</div>
            </div>
            <div v-html="parseMarkdown(item.content)"></div>
            <!-- 本次回答检索到的知识库来源 -->
            <div v-if="item.role === 'assistant' && item.sources?.length" class="source-box">
              <div class="source-title">参考资料</div>
              <div v-for="src in item.sources" :key="src.index" class="source-item">
                <div class="source-head">
                  <span class="source-index">[{{ src.index }}]</span>
                  <span class="source-name">{{ src.source }}</span>
                  <span class="source-score">相关度 {{ formatScore(src.score) }}</span>
                </div>
                <details class="source-detail">
                  <summary>查看片段</summary>
                  <p>{{ src.snippet }}</p>
                </details>
              </div>
            </div>
          </div>

        </div>
      </div>
    </el-card>
  </div>
  <!-- 输入框 -->
  <div style="margin-top:12px;display:flex;gap:8px;align-items:flex-end">
    <el-input v-model="input" type="textarea" :rows="2" placeholder="问问实验室怎么预约、开放时间..."
      @keydown.enter.exact.prevent="handleSend" @keydown.enter.shift.stop></el-input>
    <el-button type="primary" @click="handleSend" :loading="loading">发送</el-button>
  </div>
</template>

<script setup>
import { ref, reactive, nextTick } from 'vue'
import { chatStreamApi } from '@/api/ai'
import { marked } from 'marked'
import {ElMessage} from 'element-plus'
import DOMPurify from 'dompurify'  // 过滤危险的 HTML，防止 XSS 攻击

const messages = ref([
  {
    role: 'assistant',
    content:
      '你好，我是实验室预约助手。可以问规则和开放实验室，也可以说「帮我预约明天下午的实验室」，确认后我会帮你提交。'
  }
])
const input = ref('')
const loading = ref(false)
const listRef = ref()

const scrollToBottom = () => {
  nextTick(() => {
    const elem = listRef.value
    if (elem) elem.scrollTop = elem.scrollHeight
  })
}


const handleSend = async () => {
  const text = input.value.trim()
  if (!text || loading.value) return
  messages.value.push({ role: 'user', content: text })
  input.value = ''
  loading.value = true
  scrollToBottom()
  // 必须用 reactive：普通对象 push 后再改字段，视图可能不更新
  const assistant = reactive({
    role: 'assistant',
    content: '', // 正文：靠 token 一点点拼
    status: '正在思考…', // 当前状态文案
    steps: [], // 过程流水，不进下次 history
    sources: [] // 本次回答的检索来源，不进下次 history
  })
  messages.value.push(assistant)
  const history = messages.value
    .filter((item) => item.role === 'user' || item.role === 'assistant')
    .slice(0, -1) // 去掉刚插入的空助手，避免把空 content 送回去
    // 只保留 role/content；status、steps 丢掉
    .map(({ role, content }) => ({ role, content }))
  try {
    // 第二个参数是回调：每解析出一条 SSE 事件就进一次
    await chatStreamApi({ messages: history }, (evt) => {
      if (evt.type === 'status') {
        assistant.status = evt.message || '正在思考…'
      } else if (evt.type === 'tool_start') {
        const label = evt.label || evt.name || '工具'
        assistant.status = `正在${label}…`
        assistant.steps.push(`开始：${label}`)
      } else if (evt.type === 'tool_end') {
        const label = evt.label || evt.name || '工具'
        assistant.status = `${label}完成`
        assistant.steps.push(`完成：${label}`)
        if (evt.preview){
          assistant.steps.push(`输出结果${evt.preview}`)
        }
      } else if (evt.type === 'sources') {
        assistant.sources = evt.items || []
      } else if (evt.type === 'token') {
        assistant.content += evt.content || '' // 打字机：追加，不是覆盖
        assistant.status = '' // 开始出字后清掉「正在…」，避免叠在一起
      } else if (evt.type === 'done') {
        assistant.status = ''
        // 注意：不要在这里再 append 一整段正文，否则会双份
      } else if (evt.type === 'error') {
        assistant.status = ''
        if (!assistant.content) {
          assistant.content = evt.message || '请求失败'
        }
        ElMessage.error(evt.message || '请求失败')
      }
      scrollToBottom()
    })
  } catch (err) {
    assistant.status = ''
    if (!assistant.content) {
      assistant.content = err.message || '网络异常'
    }
    ElMessage.error(err.message || '网络异常')
  } finally {
    loading.value = false
    assistant.status = ''
    scrollToBottom()
  }
}

const formatScore = (score) => {
  const value = Number(score)
  if (!Number.isFinite(value)) return '-'
  return `${Math.round(value * 100)}%`
}

// 将 markdown 字符串转换为安全的 HTML 字符串
const parseMarkdown = (text) => {
  if (!text) return ''
  marked.setOptions({ breaks: true })//把\n转化成<br>
  // 使用 marked 解析，然后用 DOMPurify 清理
  const rawHtml = marked.parse(text)
  return DOMPurify.sanitize(rawHtml)
}
</script>

<style scoped>
.source-box {
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px dashed #e4e7ed;
  font-size: 12px;
  color: #606266;
}

.source-title {
  margin-bottom: 6px;
  font-weight: 600;
  color: #303133;
}

.source-item {
  margin-bottom: 6px;
}

.source-head {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: baseline;
}

.source-index {
  font-weight: 600;
  color: #409eff;
}

.source-name {
  color: #303133;
}

.source-score {
  color: #909399;
}

.source-detail {
  margin: 4px 0 0 18px;
}

.source-detail summary {
  cursor: pointer;
  color: #409eff;
}

.source-detail p {
  margin: 4px 0 0;
  line-height: 1.6;
  white-space: pre-wrap;
  color: #606266;
}
</style>
