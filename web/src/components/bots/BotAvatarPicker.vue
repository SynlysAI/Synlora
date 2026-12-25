<template>
  <a-modal
    v-if="open"
    :open="true"
    title="选择头像"
    :footer="null"
    :width="560"
    @cancel="emit('close')"
  >
    <div class="avatar-picker-body">
      <div class="seg" role="group" aria-label="头像分类">
        <button
          v-for="category in categories"
          :key="category.id"
          type="button"
          :class="{ 'is-on': activeCategory === category.id }"
          :aria-pressed="activeCategory === category.id"
          @click="activeCategory = category.id"
        >
          {{ category.label }}
        </button>
      </div>

      <p v-if="loadError" class="inline-error" role="alert">{{ loadError }}</p>
      <div v-else class="avatar-grid">
        <button
          v-for="avatar in visibleAvatars"
          :key="avatar.key"
          type="button"
          class="avatar-cell"
          :class="{ selected: isSelected({ kind: 'builtin', key: avatar.key }) }"
          :aria-pressed="isSelected({ kind: 'builtin', key: avatar.key })"
          @click="selected = { kind: 'builtin', key: avatar.key }"
        >
          <BotAvatar
            :avatar="{ kind: 'builtin', key: avatar.key }"
            :name="avatar.name"
            :size="56"
            :decorative="false"
          />
          <span>{{ avatar.name }}</span>
          <span class="avatar-key">{{ avatar.key }}</span>
        </button>
      </div>

      <div class="upload-row">
        <input
          ref="fileInputRef"
          class="sr-only"
          type="file"
          accept="image/png,image/jpeg,image/svg+xml"
          @change="onFilePicked"
        />
        <button type="button" class="btn" :disabled="uploading" @click="fileInputRef?.click()">
          <Loader2 v-if="uploading" :size="14" class="spinning" />
          <Upload v-else :size="14" />
          上传图片
        </button>
        <span class="muted small">PNG、SVG、JPG，≤1 MB，自动正方形裁切。</span>
      </div>
      <p v-if="uploadError" class="inline-error" role="alert">{{ uploadError }}</p>
      <div v-if="selected?.kind === 'upload'" class="upload-preview">
        <BotAvatar :avatar="selected" :name="name" :size="56" />
        <span class="muted small">已上传，点击「用这个头像」生效。</span>
      </div>

      <footer class="modal-foot">
        <button type="button" class="btn btn-ghost" @click="emit('close')">取消</button>
        <button type="button" class="primary-btn" :disabled="uploading" @click="confirm">
          用这个头像
        </button>
      </footer>
    </div>
  </a-modal>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { Loader2, Upload } from '@lucide/vue'
import BotAvatar from '@/components/BotAvatar.vue'
import { botApi } from '@/apis/bot_api'

const props = defineProps({
  open: { type: Boolean, default: false },
  modelValue: { type: Object, default: () => ({ kind: 'builtin', key: 'general-bot' }) },
  name: { type: String, default: 'Bot' }
})
const emit = defineEmits(['update:modelValue', 'close', 'confirm'])

const categories = ref([
  { id: 'all', label: '全部' },
  { id: 'patrol', label: '巡检' },
  { id: 'review', label: '审查' },
  { id: 'data', label: '数据' },
  { id: 'research', label: '科研' },
  { id: 'admin', label: '管理' },
  { id: 'general', label: '通用' }
])
const avatars = ref([])
const activeCategory = ref('all')
const selected = ref({ ...(props.modelValue || { kind: 'builtin', key: 'general-bot' }) })
const loadError = ref('')
const uploadError = ref('')
const uploading = ref(false)
const fileInputRef = ref(null)

const visibleAvatars = computed(() =>
  activeCategory.value === 'all'
    ? avatars.value
    : avatars.value.filter((avatar) => avatar.category === activeCategory.value)
)

const isSelected = (avatar) =>
  selected.value?.kind === 'builtin' &&
  avatar?.kind === 'builtin' &&
  selected.value?.key === avatar.key

const loadCatalog = async () => {
  if (avatars.value.length) return
  loadError.value = ''
  try {
    const response = await botApi.listAvatars()
    avatars.value = Array.isArray(response?.avatars) ? response.avatars : []
    if (Array.isArray(response?.categories) && response.categories.length) {
      categories.value = response.categories
    }
  } catch (failure) {
    loadError.value =
      failure?.response?.data?.detail?.message || failure?.message || '头像目录加载失败'
  }
}

watch(
  () => props.open,
  (open) => {
    if (!open) return
    selected.value = { ...(props.modelValue || { kind: 'builtin', key: 'general-bot' }) }
    uploadError.value = ''
    void loadCatalog()
  }
)

const cropSquare = async (file) => {
  const bitmap = await createImageBitmap(file).catch(() => null)
  if (!bitmap) throw new Error('无法读取图片，请换一张试试')
  const side = Math.min(bitmap.width, bitmap.height)
  const sx = Math.floor((bitmap.width - side) / 2)
  const sy = Math.floor((bitmap.height - side) / 2)
  const canvas = document.createElement('canvas')
  canvas.width = 512
  canvas.height = 512
  const context = canvas.getContext('2d')
  if (!context) throw new Error('浏览器不支持图片裁切')
  context.drawImage(bitmap, sx, sy, side, side, 0, 0, 512, 512)
  const mime = file.type === 'image/png' ? 'image/png' : 'image/jpeg'
  const blob = await new Promise((resolve) => canvas.toBlob(resolve, mime, 0.92))
  if (!blob) throw new Error('图片裁切失败')
  const extension = mime === 'image/png' ? 'png' : 'jpg'
  return new File([blob], `avatar.${extension}`, { type: mime })
}

const onFilePicked = async (event) => {
  const file = event.target.files?.[0]
  event.target.value = ''
  if (!file || uploading.value) return
  uploadError.value = ''
  const allowed = ['image/png', 'image/jpeg', 'image/svg+xml']
  if (!allowed.includes(file.type)) {
    uploadError.value = '头像只支持 PNG、SVG 或 JPG'
    return
  }
  if (file.size > 1024 * 1024) {
    uploadError.value = '头像大小不能超过 1 MB'
    return
  }
  uploading.value = true
  try {
    const uploadFile = file.type === 'image/svg+xml' ? file : await cropSquare(file)
    const response = await botApi.uploadAvatar(uploadFile)
    if (!response?.avatar?.url) throw new Error('上传响应不完整')
    selected.value = response.avatar
  } catch (failure) {
    uploadError.value =
      failure?.response?.data?.detail?.message || failure?.message || '头像上传失败'
  } finally {
    uploading.value = false
  }
}

const confirm = () => {
  emit('update:modelValue', { ...selected.value })
  emit('confirm', { ...selected.value })
  emit('close')
}

</script>

<style scoped>
.avatar-backdrop {
  position: fixed;
  inset: 0;
  z-index: 70;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 16px;
  background: rgb(0 0 0 / 35%);
}

.avatar-modal {
  display: flex;
  width: min(560px, 100%);
  max-height: 90vh;
  flex-direction: column;
  gap: 12px;
  padding: 18px;
  overflow-y: auto;
  border-radius: 12px;
  background: var(--gray-0);
}

.modal-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.modal-head h2 {
  margin: 0;
  font-size: 16px;
}

.icon-btn {
  display: inline-flex;
  width: 28px;
  height: 28px;
  align-items: center;
  justify-content: center;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--color-text-tertiary);
  cursor: pointer;
}

.icon-btn:hover {
  background: var(--gray-100);
}

.seg {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.seg button {
  padding: 5px 10px;
  border: 0;
  border-radius: 999px;
  background: var(--gray-100);
  color: var(--color-text-secondary);
  font-size: 11px;
  cursor: pointer;
}

.seg button.is-on {
  background: var(--main-color);
  color: var(--main-0);
}

.avatar-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(106px, 1fr));
  gap: 10px;
}

.avatar-cell {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  padding: 9px 6px;
  border: 1px solid var(--gray-150);
  border-radius: 9px;
  background: var(--gray-0);
  color: var(--color-text-secondary);
  font-size: 11px;
  cursor: pointer;
}

.avatar-cell.selected {
  border-color: var(--main-color);
  background: var(--main-30);
  box-shadow: 0 0 0 2px var(--main-200);
}

.avatar-key {
  max-width: 100%;
  overflow: hidden;
  color: var(--color-text-tertiary);
  font-size: 9px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.upload-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}

.upload-preview {
  display: flex;
  align-items: center;
  gap: 10px;
}

.btn,
.primary-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-height: 30px;
  padding: 0 11px;
  border: 1px solid var(--gray-200);
  border-radius: 7px;
  background: var(--gray-0);
  color: var(--color-text);
  font-size: 12px;
  cursor: pointer;
}

.primary-btn {
  border-color: var(--main-color);
  background: var(--main-color);
  color: var(--main-0);
}

.btn:disabled,
.primary-btn:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

.btn-ghost {
  border-color: transparent;
  background: transparent;
  color: var(--color-text-secondary);
}

.modal-foot {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 4px;
}

.inline-error {
  margin: 0;
  color: var(--color-error-700);
  font-size: 12px;
}

.muted {
  color: var(--color-text-tertiary);
}

.small {
  font-size: 11px;
}

.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}

.spinning {
  animation: spin 0.9s linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
