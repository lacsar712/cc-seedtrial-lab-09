export const locksView = `
<section class="view" v-if="tab===6">
  <header class="view-head"><h2>争用锁</h2><p class="muted">发证互斥占位：胜败以服务端锁表为准，败方只留争用痕</p></header>
  <details class="help-block">
    <summary>争用口径</summary>
    <p>双人同抢 cert:季:品种 时，只有持锁方可落正式审定证；败方争用即留痕，正式证表零增。</p>
    <p>本页颜色一律读 /api/locks/hold 的服务端判定，不按本地操作结果自绘成功色。</p>
    <p>发证正确性钉在落库边界的持锁核验，页面只做如实呈现。</p>
  </details>
  <div class="toolbar" v-if="canDispatch">
    <input v-model="lockKey" placeholder="锁键 cert:season:variety" />
    <button class="btn accent" @click="acquireLock">获取</button>
    <button class="btn" @click="releaseLock">释放</button>
    <button class="btn" @click="refreshLockHold">核验持锁</button>
  </div>
  <p class="hint" v-if="lockHold">
    锁 {{ lockHold.lock_key }}：
    <span class="pill" :class="lockHold.status==='held_by_me'?'ok':(lockHold.status==='free'?'warn':'bad')">
      {{ lockHold.status==='held_by_me'?'本方持有':(lockHold.status==='free'?'空闲可抢':'他人持有 · 争用败方') }}
    </span>
    <span class="muted" v-if="lockHold.holder">持有人 {{ lockHold.holder }}</span>
  </p>
  <table class="data-table">
    <thead><tr><th>键</th><th>持有人</th><th>获取时刻</th><th>TTL</th></tr></thead>
    <tbody>
      <tr v-for="l in locks" :key="l.lock_key">
        <td>{{ l.lock_key }}</td><td>{{ l.holder }}</td><td>{{ l.acquired_at }}</td><td class="num">{{ l.ttl_seconds }}</td>
      </tr>
    </tbody>
  </table>
</section>`;
