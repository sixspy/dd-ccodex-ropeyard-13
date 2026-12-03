const ViewDashboard = {
  props: ["msg"],
  emits: ["msg"],
  data() {
    return { data: null };
  },
  async mounted() {
    try {
      const r = await RopeApi.dashboard();
      this.data = r.data;
    } catch (e) {
      this.$emit("msg", e.message);
    }
  },
  template: `
  <div>
    <div class="panel" v-if="data">
      <h2>总览</h2>
      <p style="color:#9aadc2;white-space:pre-wrap">{{ data.blurb }}</p>
      <div class="grid" style="margin-top:12px">
        <div class="stat"><div class="k">纱锭批</div><div class="v">{{ data.lots }}</div></div>
        <div class="stat"><div class="k">已锁定批</div><div class="v">{{ data.locked_lots }}</div></div>
        <div class="stat"><div class="k">运转机次</div><div class="v">{{ data.open_runs }}</div></div>
        <div class="stat"><div class="k">已结批</div><div class="v">{{ data.closed_runs }}</div></div>
        <div class="stat"><div class="k">正式检定</div><div class="v">{{ data.formal_proofs }}</div></div>
        <div class="stat"><div class="k">影子检定</div><div class="v">{{ data.shadow_proofs }}</div></div>
        <div class="stat"><div class="k">正式发运</div><div class="v">{{ data.formal_cuts }}</div></div>
        <div class="stat"><div class="k">卷盘余长米</div><div class="v">{{ data.reel_residual_m }}</div></div>
        <div class="stat" :class="data.reconcile && !data.reconcile.ok ? 'stat-red' : 'stat-green'">
          <div class="k">喂入/落盘对账灯</div>
          <div class="v">{{ data.reconcile && data.reconcile.ok ? '齐套' : '撕裂' }}</div>
          <div style="color:#9aadc2;font-size:0.8rem">撕裂机次 {{ data.reconcile ? data.reconcile.gap_count : 0 }} / 共 {{ data.reconcile ? data.reconcile.run_count : 0 }}</div>
        </div>
      </div>
    </div>
    <div class="panel" v-if="data && data.reconcile">
      <h2>总览对账 · 喂入合计与卷盘落盘长度同屏</h2>
      <p style="color:#9aadc2">灯只由喂入合计与卷盘长度差决定；喂入为零同样参与对账，绝不回绿。差距超阈（max 5 米或喂入 8%）禁止结清。</p>
      <table>
        <thead><tr><th>机次</th><th>结批</th><th>喂入合计米</th><th>落盘长度米</th><th>差距米</th><th>阈值米</th><th>对账灯</th></tr></thead>
        <tbody>
          <tr v-for="r in data.reconcile.runs" :key="r.run_id">
            <td>{{ r.run_code }}</td><td>{{ r.closed ? '已结' : '未结' }}</td>
            <td>{{ r.meters_fed }}</td><td>{{ r.reel_length_m }}</td>
            <td>{{ r.length_gap_m }}</td><td>{{ r.tolerance_m }}</td>
            <td><span class="tag" :class="r.ok ? 'ok' : 'bad'">{{ r.ok ? '齐套' : '撕裂' }}</span></td>
          </tr>
        </tbody>
      </table>
    </div>
    <div class="panel" v-if="data">
      <h2>手册要点</h2>
      <table>
        <thead><tr><th>条目</th><th>说明</th></tr></thead>
        <tbody>
          <tr v-for="h in data.handbook" :key="h.title"><td>{{ h.title }}</td><td>{{ h.body }}</td></tr>
        </tbody>
      </table>
    </div>
  </div>`,
};
