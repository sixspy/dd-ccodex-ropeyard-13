const ViewTwistBoard = {
  emits: ["msg"],
  data() {
    return {
      board: null,
      lots: [],
      spools: [],
      form: { run_code: "", machine_id: 1, lot_id: null, target_tpi: 12, spool_ids: "", note: "" },
      readForm: { run_id: null, tpi_value: 12, tension_n: 120 },
      feedForm: { spool_id: null, meters: 100 },
      detail: null,
      rec: null,
    };
  },
  async mounted() {
    await this.reload();
  },
  methods: {
    async reload() {
      try {
        this.board = (await RopeApi.twistBoard()).data;
        this.lots = (await RopeApi.yarnLots()).items || [];
        this.spools = (await RopeApi.spools()).items || [];
      } catch (e) {
        this.$emit("msg", e.message);
      }
    },
    async openRun() {
      try {
        const spool_ids = String(this.form.spool_ids)
          .split(",")
          .map((x) => Number(x.trim()))
          .filter(Boolean);
        await RopeApi.openRun({
          run_code: this.form.run_code,
          machine_id: Number(this.form.machine_id),
          lot_id: Number(this.form.lot_id),
          target_tpi: Number(this.form.target_tpi),
          spool_ids,
          note: this.form.note,
        });
        this.$emit("msg", "机次已开");
        await this.reload();
      } catch (e) {
        this.$emit("msg", e.message);
      }
    },
    async addReading() {
      try {
        await RopeApi.addReading(Number(this.readForm.run_id), {
          tpi_value: Number(this.readForm.tpi_value),
          tension_n: Number(this.readForm.tension_n),
        });
        this.$emit("msg", "读数已记");
        await this.showDetail(Number(this.readForm.run_id));
      } catch (e) {
        this.$emit("msg", e.message);
      }
    },
    async closeRun(id) {
      try {
        await RopeApi.closeRun(id);
        this.$emit("msg", "机次已结批");
        await this.reload();
      } catch (e) {
        this.$emit("msg", e.message);
      }
    },
    async showDetail(id) {
      try {
        this.detail = (await RopeApi.twistDetail(id)).data;
        this.readForm.run_id = id;
        this.rec = (await RopeApi.reconcile(id)).data;
      } catch (e) {
        this.$emit("msg", e.message);
      }
    },
    async feed() {
      try {
        const runId = Number(this.readForm.run_id);
        await RopeApi.feedMeters(runId, {
          spool_id: Number(this.feedForm.spool_id),
          meters: Number(this.feedForm.meters),
        });
        this.$emit("msg", "喂入米数已记");
        await this.showDetail(runId);
      } catch (e) {
        this.$emit("msg", e.message);
      }
    },
    async settleRun() {
      try {
        await RopeApi.settleRun(Number(this.readForm.run_id));
        this.$emit("msg", "已结清");
        await this.showDetail(Number(this.readForm.run_id));
      } catch (e) {
        this.$emit("msg", e.message);
      }
    },
  },
  template: `
  <div>
    <div class="panel" v-if="board">
      <h2>捻绳机次</h2>
      <div class="grid">
        <div class="stat"><div class="k">运转中</div><div class="v">{{ board.open_runs }}</div></div>
        <div class="stat"><div class="k">已结批</div><div class="v">{{ board.closed_runs }}</div></div>
      </div>
      <div class="row" style="margin-top:10px">
        <label>机次号<input v-model="form.run_code"/></label>
        <label>设备
          <select v-model.number="form.machine_id">
            <option v-for="m in board.machines" :key="m.id" :value="m.id">{{ m.machine_code }}</option>
          </select>
        </label>
        <label>纱锭批
          <select v-model="form.lot_id">
            <option :value="null">选择</option>
            <option v-for="l in lots" :key="l.id" :value="l.id">{{ l.lot_code }}{{ l.locked?'':'（未锁）' }}</option>
          </select>
        </label>
        <label>目标捻度<input type="number" step="0.1" v-model.number="form.target_tpi"/></label>
        <label>纱锭ID逗号分隔<input v-model="form.spool_ids" placeholder="1,2"/></label>
        <button class="btn" @click="openRun">开机次</button>
      </div>
      <table>
        <thead><tr><th>机次</th><th>设备</th><th>批</th><th>目标捻</th><th>状态</th><th></th></tr></thead>
        <tbody>
          <tr v-for="r in board.recent" :key="r.id">
            <td>{{ r.run_code }}</td><td>{{ r.machine_id }}</td><td>{{ r.lot_id }}</td>
            <td>{{ r.target_tpi }}</td><td>{{ r.status }}</td>
            <td>
              <button class="btn secondary" @click="showDetail(r.id)">详情</button>
              <button class="btn warn" v-if="!r.closed" @click="closeRun(r.id)">结批</button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <div class="panel" v-if="detail">
      <h2>机次详情 · 均捻 {{ detail.avg_tpi }}</h2>
      <div class="row">
        <label>机次ID<input v-model.number="readForm.run_id"/></label>
        <label>捻度<input type="number" step="0.1" v-model.number="readForm.tpi_value"/></label>
        <label>张力N<input type="number" v-model.number="readForm.tension_n"/></label>
        <button class="btn" @click="addReading">记读数</button>
      </div>
      <div class="row">
        <label>喂入纱锭<input type="number" v-model.number="feedForm.spool_id"/></label>
        <label>喂入米<input type="number" v-model.number="feedForm.meters"/></label>
        <button class="btn secondary" @click="feed">记喂入</button>
      </div>
      <table>
        <thead><tr><th>序</th><th>捻度</th><th>张力</th><th>来源</th><th>时间</th></tr></thead>
        <tbody>
          <tr v-for="x in detail.readings" :key="x.id">
            <td>{{ x.seq }}</td><td>{{ x.tpi_value }}</td><td>{{ x.tension_n }}</td><td>{{ x.source }}</td><td>{{ x.captured_at }}</td>
          </tr>
        </tbody>
      </table>
      <h2 style="margin-top:14px">喂入与落盘对账</h2>
      <div v-if="rec" class="grid">
        <div class="stat"><div class="k">喂入合计米</div><div class="v">{{ rec.meters_fed }}</div></div>
        <div class="stat"><div class="k">卷盘落盘长度米</div><div class="v">{{ rec.reel_length_m }}</div></div>
        <div class="stat"><div class="k">差距米 / 阈值米</div><div class="v">{{ rec.length_gap_m }} / {{ rec.tolerance_m }}</div></div>
        <div class="stat" :class="rec.ok ? 'stat-green' : 'stat-red'">
          <div class="k">对账灯</div><div class="v">{{ rec.ok ? '齐套' : '撕裂' }}</div>
          <div style="color:#9aadc2;font-size:0.8rem">{{ rec.settled ? '已结清' : '未结清' }}</div>
        </div>
      </div>
      <div class="row" v-if="rec">
        <button class="btn warn" :disabled="!rec.ok || rec.settled" @click="settleRun">结清</button>
        <span style="color:#9aadc2;font-size:0.8rem">差距超阈禁结清；正式结清须喂入合计与落盘同源</span>
      </div>
    </div>
  </div>`,
};
