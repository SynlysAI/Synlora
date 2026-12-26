<template>
  <span
    class="bot-avatar"
    :style="avatarStyle"
    :title="title"
    :aria-hidden="decorative ? 'true' : undefined"
    :role="decorative ? undefined : 'img'"
    :aria-label="decorative ? undefined : label"
  >
    <img v-if="uploadedUrl" :src="uploadedUrl" alt="" class="bot-avatar-image" />
    <svg v-else viewBox="0 0 64 64" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <rect width="64" height="64" rx="14" fill="var(--gray-100)" />
      <g v-html="body"></g>
    </svg>
  </span>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  avatar: { type: Object, default: () => ({ kind: 'builtin', key: 'general-bot' }) },
  size: { type: Number, default: 32 },
  name: { type: String, default: 'Bot' },
  decorative: { type: Boolean, default: true }
})

const BODIES = {
  'patrol-owl':
    '<ellipse cx="32" cy="37" rx="17" ry="18" fill="#8fa3b8"/><path d="M17 23l5-9 5 8z" fill="#8fa3b8"/><path d="M47 23l-5-9-5 8z" fill="#8fa3b8"/><circle cx="25" cy="34" r="7" fill="#fff"/><circle cx="39" cy="34" r="7" fill="#fff"/><circle cx="26" cy="35" r="3" fill="#2b3440"/><circle cx="38" cy="35" r="3" fill="#2b3440"/><path d="M32 39l-3 5h6z" fill="#e0a458"/><ellipse cx="32" cy="48" rx="9" ry="5" fill="#b9c7d6"/>',
  'patrol-hound':
    '<rect x="14" y="20" width="36" height="30" rx="12" fill="#c9a27e"/><rect x="8" y="22" width="9" height="18" rx="4.5" fill="#a9825f"/><rect x="47" y="22" width="9" height="18" rx="4.5" fill="#a9825f"/><rect x="22" y="35" width="20" height="13" rx="6.5" fill="#ead9c6"/><circle cx="24" cy="31" r="2.6" fill="#2b3440"/><circle cx="40" cy="31" r="2.6" fill="#2b3440"/><ellipse cx="32" cy="39" rx="3.4" ry="2.4" fill="#2b3440"/>',
  'patrol-cat':
    '<path d="M20 22l2-10 8 7h4l8-7 2 10v16a12 12 0 0 1-24 0z" fill="#8fa3b8"/><circle cx="25" cy="33" r="2.6" fill="#2b3440"/><circle cx="39" cy="33" r="2.6" fill="#2b3440"/><path d="M29 40l3 3 3-3z" fill="#e0a458"/><rect x="20" y="45" width="24" height="5" rx="2.5" fill="#b9c7d6"/>',
  'patrol-fox':
    '<path d="M16 26l6-10 10 6 10-6 6 10-6 22H22z" fill="#c48a5a"/><path d="M24 44h16l-8 7z" fill="#fff"/><circle cx="26" cy="34" r="2.5" fill="#2b3440"/><circle cx="38" cy="34" r="2.5" fill="#2b3440"/><circle cx="32" cy="46" r="2.5" fill="#2b3440"/>',
  'review-fox':
    '<path d="M32 52L12 27l8-11 12 8 12-8 8 11z" fill="#d08a5b"/><path d="M32 52L21 37h22z" fill="#fff"/><circle cx="25" cy="33" r="2.6" fill="#2b3440"/><circle cx="39" cy="33" r="2.6" fill="#2b3440"/><circle cx="32" cy="45" r="2.8" fill="#2b3440"/>',
  'review-owl':
    '<ellipse cx="32" cy="37" rx="17" ry="18" fill="#8b7fa8"/><path d="M18 23l4-9 6 8z" fill="#8b7fa8"/><path d="M46 23l-4-9-6 8z" fill="#8b7fa8"/><circle cx="25" cy="34" r="7" fill="#fff"/><circle cx="39" cy="34" r="7" fill="#fff"/><circle cx="25" cy="34" r="5" fill="none" stroke="#2b3440" stroke-width="2"/><circle cx="39" cy="34" r="5" fill="none" stroke="#2b3440" stroke-width="2"/><path d="M30 33h4" stroke="#2b3440" stroke-width="2"/><circle cx="25" cy="34" r="2.2" fill="#2b3440"/><circle cx="39" cy="34" r="2.2" fill="#2b3440"/><path d="M32 40l-3 4h6z" fill="#e0a458"/>',
  'review-badger':
    '<ellipse cx="32" cy="37" rx="18" ry="17" fill="#6b7280"/><path d="M32 20v30" stroke="#fff" stroke-width="8"/><circle cx="23" cy="34" r="3" fill="#2b3440"/><circle cx="41" cy="34" r="3" fill="#2b3440"/><ellipse cx="32" cy="43" rx="4" ry="3" fill="#2b3440"/><circle cx="28" cy="50" r="2" fill="#fff"/><circle cx="36" cy="50" r="2" fill="#fff"/>',
  'review-magpie':
    '<ellipse cx="32" cy="36" rx="16" ry="17" fill="#2b3440"/><ellipse cx="32" cy="41" rx="9" ry="10" fill="#fff"/><path d="M32 24l7 5-7 5z" fill="#e0a458"/><circle cx="26" cy="31" r="2.4" fill="#fff"/><circle cx="38" cy="31" r="2.4" fill="#fff"/><circle cx="26" cy="31" r="1.2" fill="#2b3440"/><circle cx="38" cy="31" r="1.2" fill="#2b3440"/>',
  'data-octopus':
    '<circle cx="32" cy="30" r="16" fill="#9db8a5"/><rect x="13" y="38" width="6" height="14" rx="3" fill="#9db8a5"/><rect x="22" y="41" width="6" height="13" rx="3" fill="#9db8a5"/><rect x="36" y="41" width="6" height="13" rx="3" fill="#9db8a5"/><rect x="45" y="38" width="6" height="14" rx="3" fill="#9db8a5"/><circle cx="26" cy="30" r="3" fill="#2b3440"/><circle cx="38" cy="30" r="3" fill="#2b3440"/><circle cx="32" cy="38" r="2" fill="#2b3440"/>',
  'data-beaver':
    '<ellipse cx="32" cy="35" rx="17" ry="16" fill="#b08358"/><circle cx="19" cy="22" r="6" fill="#946a45"/><circle cx="45" cy="22" r="6" fill="#946a45"/><ellipse cx="32" cy="43" rx="11" ry="9" fill="#e9d6bf"/><circle cx="25" cy="32" r="2.6" fill="#2b3440"/><circle cx="39" cy="32" r="2.6" fill="#2b3440"/><rect x="29" y="42" width="6" height="8" rx="1.5" fill="#fff"/><path d="M32 41v9" stroke="#2b3440" stroke-width="1.5"/>',
  'data-otter':
    '<ellipse cx="32" cy="37" rx="17" ry="16" fill="#a97f5f"/><circle cx="20" cy="24" r="5" fill="#946a45"/><circle cx="44" cy="24" r="5" fill="#946a45"/><ellipse cx="32" cy="44" rx="10" ry="8" fill="#f0dfca"/><circle cx="26" cy="33" r="2.5" fill="#2b3440"/><circle cx="38" cy="33" r="2.5" fill="#2b3440"/><ellipse cx="32" cy="39" rx="3" ry="2.2" fill="#2b3440"/><path d="M20 43h6M20 47h6M38 43h6M38 47h6" stroke="#2b3440" stroke-width="1.2"/>',
  'data-turtle':
    '<ellipse cx="32" cy="39" rx="19" ry="14" fill="#6f9d7c"/><path d="M20 39h24M26 29v20M38 29v20" stroke="#4a7760" stroke-width="1.5"/><circle cx="32" cy="23" r="8" fill="#8fc2a0"/><circle cx="29" cy="22" r="1.8" fill="#2b3440"/><circle cx="35" cy="22" r="1.8" fill="#2b3440"/><rect x="12" y="42" width="6" height="9" rx="3" fill="#8fc2a0"/><rect x="46" y="42" width="6" height="9" rx="3" fill="#8fc2a0"/>',
  'research-rabbit':
    '<rect x="21" y="8" width="8" height="22" rx="4" fill="#d9d3e3"/><rect x="35" y="8" width="8" height="22" rx="4" fill="#d9d3e3"/><circle cx="32" cy="39" r="15" fill="#e6e1ee"/><circle cx="26" cy="37" r="2.6" fill="#2b3440"/><circle cx="38" cy="37" r="2.6" fill="#2b3440"/><ellipse cx="32" cy="44" rx="2.6" ry="2" fill="#d08a9a"/>',
  'research-deer':
    '<path d="M22 27l-6-9M22 24l-8-2M42 27l6-9M42 24l8-2" stroke="#a67c52" stroke-width="3" stroke-linecap="round"/><ellipse cx="32" cy="38" rx="15" ry="17" fill="#c69a6b"/><ellipse cx="32" cy="44" rx="8" ry="9" fill="#f1e3cf"/><circle cx="26" cy="34" r="2.6" fill="#2b3440"/><circle cx="38" cy="34" r="2.6" fill="#2b3440"/><ellipse cx="32" cy="42" rx="3" ry="2.2" fill="#2b3440"/>',
  'research-whale':
    '<ellipse cx="32" cy="39" rx="19" ry="12" fill="#6b93b8"/><path d="M45 39l8-6v12z" fill="#6b93b8"/><ellipse cx="33" cy="45" rx="11" ry="5" fill="#e8f0f7"/><circle cx="24" cy="36" r="2.4" fill="#2b3440"/><path d="M27 24c0-5 5-5 5 0M32 24c0-4 4-4 4 0" stroke="#8fc2e0" stroke-width="2" fill="none" stroke-linecap="round"/>',
  'research-hedgehog':
    '<path d="M14 38l5-12 4 5 4-10 4 8 5-9 4 10 5-5 3 13a15 15 0 0 1-34 0z" fill="#8b6b4f"/><ellipse cx="32" cy="44" rx="12" ry="9" fill="#e7d4bd"/><circle cx="27" cy="42" r="2.2" fill="#2b3440"/><circle cx="37" cy="42" r="2.2" fill="#2b3440"/><ellipse cx="32" cy="47" rx="2.6" ry="2" fill="#2b3440"/>',
  'admin-penguin':
    '<ellipse cx="32" cy="36" rx="16" ry="18" fill="#55657a"/><ellipse cx="32" cy="41" rx="10" ry="11" fill="#fff"/><circle cx="26" cy="30" r="3" fill="#fff"/><circle cx="38" cy="30" r="3" fill="#fff"/><circle cx="26" cy="30" r="1.5" fill="#2b3440"/><circle cx="38" cy="30" r="1.5" fill="#2b3440"/><path d="M32 34l-4 3h8z" fill="#e0a458"/>',
  'admin-elephant':
    '<ellipse cx="32" cy="34" rx="18" ry="16" fill="#9aa7b5"/><circle cx="19" cy="28" r="7" fill="#8895a5"/><circle cx="45" cy="28" r="7" fill="#8895a5"/><path d="M32 38c0 8 2 13 5 17 3 3 8 1 7-3" stroke="#9aa7b5" stroke-width="7" fill="none" stroke-linecap="round"/><circle cx="25" cy="33" r="2.4" fill="#2b3440"/><circle cx="39" cy="33" r="2.4" fill="#2b3440"/>',
  'admin-bear':
    '<circle cx="19" cy="22" r="7" fill="#8b6a4e"/><circle cx="45" cy="22" r="7" fill="#8b6a4e"/><ellipse cx="32" cy="37" rx="17" ry="16" fill="#a9805f"/><ellipse cx="32" cy="44" rx="9" ry="7" fill="#ead6c1"/><circle cx="26" cy="33" r="2.5" fill="#2b3440"/><circle cx="38" cy="33" r="2.5" fill="#2b3440"/><ellipse cx="32" cy="40" rx="3.2" ry="2.4" fill="#2b3440"/><path d="M29 48c2 2 4 2 6 0" stroke="#2b3440" stroke-width="1.5" fill="none"/>',
  'admin-goat':
    '<path d="M22 24c-4-8-1-12 3-14M42 24c4-8 1-12-3-14" stroke="#b9a48a" stroke-width="4" fill="none" stroke-linecap="round"/><ellipse cx="32" cy="38" rx="15" ry="17" fill="#e6d9c8"/><path d="M24 48c2 6 6 8 8 8s6-2 8-8z" fill="#f5efe6"/><circle cx="26" cy="34" r="2.5" fill="#2b3440"/><circle cx="38" cy="34" r="2.5" fill="#2b3440"/><ellipse cx="32" cy="43" rx="3" ry="2.2" fill="#2b3440"/>',
  'general-bot':
    '<rect x="31" y="13" width="2" height="9" fill="#a8b3bd"/><circle cx="32" cy="12" r="3" fill="#e0a458"/><rect x="14" y="22" width="36" height="28" rx="8" fill="#a8b3bd"/><rect x="21" y="30" width="7" height="8" rx="3" fill="#fff"/><rect x="36" y="30" width="7" height="8" rx="3" fill="#fff"/><rect x="23" y="32" width="3" height="4" rx="1.5" fill="#2b3440"/><rect x="38" y="32" width="3" height="4" rx="1.5" fill="#2b3440"/><rect x="25" y="42" width="14" height="3" rx="1.5" fill="#2b3440"/>',
  'general-duck':
    '<circle cx="32" cy="36" r="16" fill="#e0c088"/><path d="M30 12c4 0 6 3 6 6-3-1-5-1-8 0 0-3 0-5 2-6z" fill="#e0c088"/><circle cx="26" cy="33" r="2.6" fill="#2b3440"/><circle cx="38" cy="33" r="2.6" fill="#2b3440"/><rect x="24" y="40" width="16" height="7" rx="3.5" fill="#d98a4a"/>',
  'general-cat':
    '<path d="M19 24l2-11 9 8h4l9-8 2 11v17a13 13 0 0 1-26 0z" fill="#e0a458"/><circle cx="25" cy="34" r="2.6" fill="#2b3440"/><circle cx="39" cy="34" r="2.6" fill="#2b3440"/><path d="M29 41l3 3 3-3z" fill="#2b3440"/><rect x="20" y="45" width="24" height="5" rx="2.5" fill="#f4d7a6"/>',
  'general-panda':
    '<circle cx="19" cy="22" r="7" fill="#2b3440"/><circle cx="45" cy="22" r="7" fill="#2b3440"/><ellipse cx="32" cy="37" rx="17" ry="17" fill="#fff"/><ellipse cx="24" cy="34" rx="6" ry="7" fill="#2b3440"/><ellipse cx="40" cy="34" rx="6" ry="7" fill="#2b3440"/><circle cx="24" cy="34" r="2.2" fill="#fff"/><circle cx="40" cy="34" r="2.2" fill="#fff"/><ellipse cx="32" cy="43" rx="3" ry="2.2" fill="#2b3440"/>'
}

const uploadedUrl = computed(() =>
  props.avatar?.kind === 'upload' && props.avatar?.url ? String(props.avatar.url) : ''
)
const body = computed(() => BODIES[props.avatar?.key] || BODIES['general-bot'])
const radius = computed(() => (props.size >= 40 ? 11 : props.size >= 28 ? 8 : 7))
const avatarStyle = computed(() => ({
  width: `${props.size}px`,
  height: `${props.size}px`,
  borderRadius: `${radius.value}px`
}))
const label = computed(() => `${props.name} 的头像`)
const title = computed(() => (props.decorative ? props.name : undefined))
</script>

<style scoped>
.bot-avatar {
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  background: var(--gray-100);
}

.bot-avatar svg,
.bot-avatar-image {
  display: block;
  width: 100%;
  height: 100%;
}

.bot-avatar-image {
  object-fit: cover;
}
</style>
