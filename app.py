import re
import io
import psycopg2
import pandas as pd
import streamlit as st
import plotly.express as px
from datetime import datetime, date
from psycopg2.extras import execute_values
import warnings

warnings.filterwarnings("ignore", category=UserWarning)

# --- 读取云端数据库连接串 ---
try:
    DB_URI = st.secrets["DB_URI"]
except Exception:
    st.error("⚠️ 未找到数据库配置！请确保你在 `.streamlit/secrets.toml` 文件中正确配置了 `DB_URI`。")
    st.stop()

def get_conn():
    return psycopg2.connect(DB_URI)

def init_db():
    try:
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                CREATE TABLE IF NOT EXISTS customers (
                    id SERIAL PRIMARY KEY,
                    name TEXT, project TEXT, journal TEXT, amount REAL, profit REAL,
                    progress TEXT, phone TEXT, region TEXT, address TEXT, deal_date TEXT,
                    publish_time TEXT, channel TEXT, referrer TEXT, remark TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """)
            conn.commit()
    except Exception as e:
        st.error(f"❌ 连接云端数据库失败！错误信息：{e}")
        st.stop()

# --- 辅助清洗函数 ---
def clean_phone(v):
    if pd.isna(v): return None
    s = re.sub(r"\D", "", str(v))
    if s.startswith("86") and len(s) == 13: s = s[2:]
    return s

def clean_text(v):
    if pd.isna(v): return None
    s = str(v).strip().replace("\u3000", " ")
    return s or None

def clean_money(v):
    if pd.isna(v): return 0.0
    s = re.sub(r"[^\d.]", "", str(v))
    try: return float(s)
    except: return 0.0

def strip_emoji(text):
    if not text: return text
    return re.sub(r'^[🟢🔴🔵⚪]\s*', '', str(text))

def get_status_emoji(status):
    if not status or pd.isna(status):
        return "⚪"
    s = str(status)
    if "退" in s:
        return "🔴"
    if any(kw in s for kw in ["出刊", "结束", "完成", "邮寄", "下证", "授权", "交付"]):
        return "🔵"
    return "🟢"

# --- 导入逻辑 ---
FIELD_LABELS = {
    "name": "姓名", "project": "项目", "journal": "期刊", "amount": "金额",
    "profit": "利润", "progress": "进度", "phone": "电话", "region": "地区",
    "address": "邮寄地址", "deal_date": "成交日期", "publish_time": "见刊时间",
    "channel": "渠道", "referrer": "介绍人", "remark": "备注",
}
FIELD_ALIASES = {
    "name": ["姓名", "客户姓名", "联系人"], "project": ["项目"],
    "journal": ["期刊", "期刊名称"], "amount": ["金额", "总金额"],
    "profit": ["利润"], "progress": ["进度", "当前进度"],
    "phone": ["电话", "手机号", "联系电话"], "region": ["地区", "省份"],
    "address": ["邮寄地址", "地址"], "deal_date": ["成交日期"],
    "publish_time": ["见刊时间", "预计见刊"], "channel": ["渠道", "来源"],
    "referrer": ["介绍人"], "remark": ["备注"],
}

def auto_map(columns):
    mapping = {}
    for field, aliases in FIELD_ALIASES.items():
        for col in columns:
            if str(col).strip() in aliases:
                mapping[field] = col
                break
    return mapping

def build_records(df, mapping):
    records, errors = [], []
    for idx, row in df.iterrows():
        rec = []
        for field in FIELD_LABELS:
            col = mapping.get(field)
            if col and col in df.columns:
                if field in ["amount", "profit"]:
                    rec.append(clean_money(row[col]))
                elif field == "phone":
                    rec.append(clean_phone(row[col]))
                else:
                    rec.append(clean_text(row[col]))
            else:
                rec.append(None)
        if not rec[0] and not rec[2]:
            continue
        records.append(tuple(rec))
    return records, errors

def do_import(df, mapping):
    records, errors = build_records(df, mapping)
    stats = {"insert": 0, "skip": 0}
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM customers")
            count = cur.fetchone()[0]
            
            if count == 0:
                if records:
                    insert_query = """
                        INSERT INTO customers(name, project, journal, amount, profit, 
                        progress, phone, region, address, deal_date, publish_time, 
                        channel, referrer, remark) VALUES %s
                    """
                    execute_values(cur, insert_query, records)
                    stats["insert"] = len(records)
            else:
                cur.execute("SELECT name, journal, deal_date FROM customers")
                existing = set(cur.fetchall())
                to_insert = []
                for r in records:
                    key = (r[0], r[2], r[9])
                    if key in existing:
                        stats["skip"] += 1
                    else:
                        to_insert.append(r)
                        existing.add(key) 
                
                if to_insert:
                    insert_query = """
                        INSERT INTO customers(name, project, journal, amount, profit, 
                        progress, phone, region, address, deal_date, publish_time, 
                        channel, referrer, remark) VALUES %s
                    """
                    execute_values(cur, insert_query, to_insert)
                    stats["insert"] = len(to_insert)
        conn.commit()
    except Exception as e:
        st.error(f"导入失败: {e}")
    finally:
        conn.close()
    return stats

# --- 页面初始化 ---
init_db()
st.set_page_config(page_title="客户订单管理系统", layout="wide")
st.markdown("<style>#MainMenu {visibility: hidden;} header {visibility: hidden;} footer {visibility: hidden;}</style>", unsafe_allow_html=True)
st.title("客户/订单管理系统")

tab_stats, tab_customers, tab_import, tab_manage, tab_help = st.tabs(["📊 数据统计", "📋 数据管理", "导入数据", "批量删除/清空", "使用说明"])

# ==================== 统计看板 ====================
with tab_stats:
    conn = get_conn()
    df_all = pd.read_sql_query("SELECT * FROM customers", conn)
    conn.close()

    if df_all.empty:
        st.info("暂无数据可供统计。")
    else:
        # 先对全量数据统一解析日期
        df_all['date_parsed'] = pd.to_datetime(
            df_all['deal_date'].astype(str).str.replace('.', '-', regex=False), errors='coerce'
        )
        df_all['ym_tuple'] = df_all['date_parsed'].apply(
            lambda x: (x.year, x.month) if pd.notna(x) else None
        )
        df_all['year_month'] = df_all['date_parsed'].apply(
            lambda x: f"{x.year}.{x.month:02d}" if pd.notna(x) else None
        )

        # 有效数据（排除退款）
        df_valid = df_all[~df_all['progress'].fillna('').str.contains('退款')].copy()

        st.markdown("### 🗓️ 时间范围筛选")
        has_valid_date = df_all['date_parsed'].notna().any()

        if not has_valid_date:
            st.warning("暂无有效的成交日期数据，以下展示全部数据。")
            df_filtered_all = df_all
            df_filtered = df_valid
            range_label = "全部数据"
        else:
            data_years = sorted(df_all['date_parsed'].dropna().dt.year.unique().astype(int).tolist())
            all_years = sorted(set(data_years + [date.today().year]))
            year_options = [f"{y}年" for y in all_years]
            month_options = [f"{m}月" for m in range(1, 13)]

            latest_date = df_all['date_parsed'].dropna().max()
            earliest_date = df_all['date_parsed'].dropna().min()

            filter_mode = st.radio(
                "筛选方式",
                ["单月统计", "区间统计"],
                horizontal=True,
                label_visibility="collapsed"
            )

            if filter_mode == "单月统计":
                c_year, c_month = st.columns(2)
                default_y_str = f"{latest_date.year}年"
                default_m_str = f"{latest_date.month}月"

                sel_y = c_year.selectbox(
                    "年份", year_options,
                    index=year_options.index(default_y_str) if default_y_str in year_options else 0,
                    key="single_year"
                )
                sel_m = c_month.selectbox(
                    "月份", month_options,
                    index=month_options.index(default_m_str) if default_m_str in month_options else 0,
                    key="single_month"
                )

                start_tuple = (int(sel_y.replace("年", "")), int(sel_m.replace("月", "")))
                end_tuple = start_tuple
            else:
                c1, c2, c3, c4 = st.columns(4)
                ey_str = f"{earliest_date.year}年"
                em_str = f"{earliest_date.month}月"
                ly_str = f"{latest_date.year}年"
                lm_str = f"{latest_date.month}月"

                sy_sel = c1.selectbox(
                    "起始年份", year_options,
                    index=year_options.index(ey_str) if ey_str in year_options else 0,
                    key="range_start_year"
                )
                sm_sel = c2.selectbox(
                    "起始月份", month_options,
                    index=month_options.index(em_str) if em_str in month_options else 0,
                    key="range_start_month"
                )
                ey_sel = c3.selectbox(
                    "结束年份", year_options,
                    index=year_options.index(ly_str) if ly_str in year_options else len(year_options) - 1,
                    key="range_end_year"
                )
                em_sel = c4.selectbox(
                    "结束月份", month_options,
                    index=month_options.index(lm_str) if lm_str in month_options else latest_date.month - 1,
                    key="range_end_month"
                )

                start_tuple = (int(sy_sel.replace("年", "")), int(sm_sel.replace("月", "")))
                end_tuple = (int(ey_sel.replace("年", "")), int(em_sel.replace("月", "")))

                if start_tuple > end_tuple:
                    st.warning("⚠️ 起始时间晚于结束时间，已自动为您对调起止时间。")
                    start_tuple, end_tuple = end_tuple, start_tuple

            # 同时按时间过滤全量数据和有效数据
            df_filtered_all = df_all[
                df_all['ym_tuple'].apply(lambda t: t is not None and start_tuple <= t <= end_tuple)
            ]
            df_filtered = df_valid[
                df_valid['ym_tuple'].apply(lambda t: t is not None and start_tuple <= t <= end_tuple)
            ]

            if start_tuple == end_tuple:
                range_label = f"{start_tuple[0]}年{start_tuple[1]}月"
            else:
                range_label = f"{start_tuple[0]}年{start_tuple[1]}月 ~ {end_tuple[0]}年{end_tuple[1]}月"

        st.divider()
        st.caption(f"📌 当前统计范围：**{range_label}**（范围内总订单 {len(df_filtered_all)} 单，其中有效订单 {len(df_filtered)} 单）")

        col1, col2, col3, col4 = st.columns(4)
        total_amount = df_filtered['amount'].sum()
        total_profit = df_filtered['profit'].sum()
        refund_amount = df_filtered_all[
            df_filtered_all['progress'].fillna('').str.contains('退款')
        ]['amount'].sum()
        total_orders = len(df_filtered_all)

        col1.metric("有效总成交额 (当前筛选)", f"¥ {total_amount:,.2f}")
        col2.metric("有效总利润 (当前筛选)", f"¥ {total_profit:,.2f}")
        col3.metric("已退款总额 (当前筛选)", f"¥ {refund_amount:,.2f}")
        col4.metric("总客户单数 (当前筛选)", f"{total_orders} 单")

        st.divider()

        st.subheader("📅 月度业绩趋势")
        df_monthly = df_filtered.dropna(subset=['year_month']).groupby('year_month')[['amount', 'profit']].sum().reset_index()
        
        if not df_monthly.empty:
            df_monthly['sort_key'] = df_monthly['year_month'].apply(lambda x: (int(x.split('.')[0]), int(x.split('.')[1])))
            df_monthly = df_monthly.sort_values('sort_key').drop(columns=['sort_key'])
            df_monthly.rename(columns={'amount': '成交金额', 'profit': '利润', 'year_month': '月份'}, inplace=True)
            
            fig_month = px.bar(df_monthly, x='月份', y=['成交金额', '利润'], 
                               barmode='group', title="月度成交额与利润趋势",
                               color_discrete_sequence=['#1f77b4', '#ff7f0e'])
            fig_month.update_xaxes(type='category')
            fig_month.update_layout(yaxis_title="金额 (元)", legend_title_text="")
            
            st.plotly_chart(fig_month, width="stretch")
        else:
            st.info("当前筛选范围内没有数据。")

        st.divider()

        st.subheader("🏆 多维度业绩排行 (前 10 名)")
        dim_choice = st.selectbox("选择统计维度", ["渠道", "介绍人", "姓名"])
        col_name = "channel" if dim_choice == "渠道" else ("referrer" if dim_choice == "介绍人" else "name")
            
        df_dim = df_filtered.dropna(subset=[col_name]).groupby(col_name)[['amount', 'profit']].sum().reset_index()
        df_dim = df_dim.sort_values(by='amount', ascending=False).head(10)
        
        if not df_dim.empty:
            df_dim_display = df_dim.copy()
            df_dim_display.rename(columns={col_name: dim_choice, 'amount': '成交金额', 'profit': '利润'}, inplace=True)
            
            fig_dim = px.bar(df_dim_display, x=dim_choice, y=['成交金额', '利润'], 
                             barmode='group', title=f"按【{dim_choice}】的业绩排行 (Top 10)",
                             color_discrete_sequence=['#1f77b4', '#ff7f0e'])
            fig_dim.update_xaxes(type='category')
            fig_dim.update_layout(yaxis_title="金额 (元)", legend_title_text="")
            
            st.plotly_chart(fig_dim, width="stretch")

            st.markdown(f"**📋 【{dim_choice}】排行榜详细数据**")
            st.dataframe(df_dim_display, width="stretch", hide_index=True)
        else:
            st.info(f"当前筛选范围内暂无【{dim_choice}】相关数据。")


# ==================== 数据管理 ====================
with tab_customers:
    with st.expander("➕ 手动添加单条客户记录", expanded=False):
        with st.form("add_customer_form"):
            st.markdown("带 * 为必填项（姓名和期刊至少填一项）")
            col1, col2, col3 = st.columns(3)
            f_name = col1.text_input("姓名 *")
            project_options = ["发表", "写发", "专利", "软著", "著作", "其他"]
            f_project = col2.selectbox("项目", project_options)
            f_journal = col3.text_input("期刊 *")
            
            col4, col5, col6 = st.columns(3)
            f_amount = col4.number_input("金额 (元)", min_value=0.0, step=100.0, format="%.2f")
            f_profit = col5.number_input("利润 (元)", min_value=0.0, step=50.0, format="%.2f")
            f_progress = col6.selectbox("进度", ["已出刊", "等出刊", "已付全款", "已付定金", "已退款", "其他"])
            
            col7, col8, col9 = st.columns(3)
            f_phone = col7.text_input("电话")
            f_region = col8.text_input("地区")
            f_address = col9.text_input("邮寄地址")
            
            col10, col11, col12 = st.columns(3)
            f_deal_date_obj = col10.date_input("成交日期", value=date.today())
            
            with col11:
                cy = date.today().year
                years = ["未选择"] + [f"{cy + i}年" for i in range(3)]
                months = ["未选择"] + [f"{i}月" for i in range(1, 13)]
                
                yy_col, mm_col = st.columns(2)
                sel_yy = yy_col.selectbox("见刊时间", years, key="pub_yy")
                sel_mm = mm_col.selectbox(" ", months, key="pub_mm")
                
                f_publish_time_str = ""
                if sel_yy != "未选择" and sel_mm != "未选择":
                    year_str = sel_yy.replace("年", "")
                    m_str = sel_mm.replace("月", "")
                    f_publish_time_str = f"{year_str}.{int(m_str):02d}"
            
            f_channel = col12.text_input("渠道")
            
            col13, col14 = st.columns(2)
            f_referrer = col13.text_input("介绍人")
            f_remark = col14.text_input("备注")
            
            if st.form_submit_button("保存并添加", type="primary"):
                if not f_name and not f_journal:
                    st.error("姓名和期刊不能同时为空！")
                else:
                    deal_date_str = f_deal_date_obj.strftime('%Y.%m.%d') if f_deal_date_obj else None
                    
                    conn = get_conn()
                    try:
                        with conn.cursor() as cur:
                            cur.execute("""
                                INSERT INTO customers(name, project, journal, amount, profit, 
                                progress, phone, region, address, deal_date, publish_time, 
                                channel, referrer, remark) 
                                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                            """, (
                                clean_text(f_name), clean_text(f_project), clean_text(f_journal),
                                f_amount, f_profit, clean_text(f_progress),
                                clean_phone(f_phone), clean_text(f_region), clean_text(f_address),
                                deal_date_str, f_publish_time_str if f_publish_time_str else None, clean_text(f_channel),
                                clean_text(f_referrer), clean_text(f_remark)
                            ))
                        conn.commit()
                        st.success(f"成功添加客户：{f_name if f_name else f_journal}")
                        st.rerun()
                    except Exception as e:
                        st.error(f"添加失败: {e}")
                    finally:
                        conn.close()

    conn = get_conn()
    df_cust = pd.read_sql_query("SELECT * FROM customers", conn)
    conn.close()

    if df_cust.empty:
        st.info("云端暂无数据，请在上方手动添加或去导入数据。")
    else:
        fixed_cols = ['name', 'project', 'journal', 'amount', 'profit', 'progress', 'phone', 
                      'region', 'address', 'deal_date', 'publish_time', 'channel', 'referrer', 'remark', 'id']
        
        df_cust = df_cust.drop(columns=['created_at'])
        df_cust = df_cust[fixed_cols]

        col_search, col_filter, col_sort = st.columns([2, 1, 1])
        with col_search:
            q = st.text_input("🔍 搜索（姓名 / 期刊 / 电话 / 介绍人）")
        with col_filter:
            progress_list = df_cust["progress"].dropna().unique().tolist()
            selected_progress = st.multiselect("按进度筛选", progress_list, placeholder="请选择...")
        with col_sort:
            sort_choice = st.selectbox("表格排序方式", [
                "按日期降序 (最新在顶部)", 
                "按日期升序 (最新在底部)",
                "按系统ID升序",
                "按系统ID降序"
            ])

        view = df_cust.copy()
        if q:
            mask = view[["name", "journal", "phone", "referrer"]].fillna("").astype(str).apply(
                lambda col: col.str.contains(q, case=False, na=False)
            ).any(axis=1)
            view = view[mask]
        if selected_progress:
            view = view[view["progress"].isin(selected_progress)]

        view['temp_date'] = pd.to_datetime(view['deal_date'].astype(str).str.replace('.', '-', regex=False), errors='coerce')
        
        if sort_choice == "按日期升序 (最新在底部)":
            view = view.sort_values(by=['temp_date', 'id'], ascending=[True, True], na_position='last')
        elif sort_choice == "按日期降序 (最新在顶部)":
            view = view.sort_values(by=['temp_date', 'id'], ascending=[False, False], na_position='last')
        elif sort_choice == "按系统ID升序":
            view = view.sort_values(by=['id'], ascending=[True])
        elif sort_choice == "按系统ID降序":
            view = view.sort_values(by=['id'], ascending=[False])
            
        view = view.drop(columns=['temp_date'])

        view_display = view.copy()
        view_display["progress"] = view_display["progress"].apply(
            lambda x: f"{get_status_emoji(x)} {x}" if pd.notna(x) else x
        )

        st.caption(f"当前显示 {len(view_display)} 条记录。*(注：点击表头的排序只是临时预览，刷新后会恢复为您选定的排序方式)*")
        
        column_config = {
            "name": "姓名", "project": "项目", "journal": "期刊",
            "amount": st.column_config.NumberColumn("金额 (元)", format="%d"),
            "profit": st.column_config.NumberColumn("利润 (元)", format="%d"),
            "progress": "进度",
            "phone": "电话", "region": "地区",
            "address": st.column_config.TextColumn("邮寄地址", width="medium"),
            "deal_date": "成交日期", "publish_time": "见刊时间",
            "channel": "渠道", "referrer": "介绍人",
            "remark": st.column_config.TextColumn("备注", width="small"),
            "id": st.column_config.NumberColumn("系统ID", width="small")
        }

        edited = st.data_editor(
            view_display, width="stretch", hide_index=True,
            num_rows="fixed", disabled=["id"], 
            column_config=column_config, 
            column_order=fixed_cols,
            key="customer_editor"
        )

        if st.button("保存表格修改"):
            conn = get_conn()
            try:
                with conn.cursor() as cur:
                    for _, r in edited.iterrows():
                        if pd.isna(r["id"]): continue
                        raw_progress = strip_emoji(r["progress"])
                        cur.execute("""
                            UPDATE customers
                            SET name=%s, project=%s, journal=%s, amount=%s, profit=%s, 
                                progress=%s, phone=%s, region=%s, address=%s, deal_date=%s, publish_time=%s, 
                                channel=%s, referrer=%s, remark=%s WHERE id=%s
                        """, (
                            clean_text(r["name"]), clean_text(r["project"]), clean_text(r["journal"]),
                            clean_money(r["amount"]), clean_money(r["profit"]), clean_text(raw_progress),
                            clean_phone(r["phone"]), clean_text(r["region"]), clean_text(r["address"]),
                            clean_text(r["deal_date"]), clean_text(r["publish_time"]), clean_text(r["channel"]), 
                            clean_text(r["referrer"]), clean_text(r["remark"]), int(r["id"])
                        ))
                conn.commit()
                st.success("修改已保存")
                st.rerun()
            except Exception as e:
                st.error(f"保存失败: {e}")
            finally:
                conn.close()

        st.divider()
        col_op1, col_op2 = st.columns([1, 1])
        
        with col_op1:
            st.subheader("📋 快捷查看与复制")
            customer_options = {f"ID {row['id']} - {row['name']} - {row['journal']}": row for _, row in view.iterrows()}
            if customer_options:
                selected_cust_key = st.selectbox("选择要查看的客户：", list(customer_options.keys()))
                selected_row = customer_options[selected_cust_key]
                c1, c2 = st.columns(2)
                with c1:
                    st.markdown("**📞 联系电话**")
                    st.code(selected_row['phone'] if pd.notna(selected_row['phone']) else "无电话", language="text")
                with c2:
                    st.markdown("**🏠 完整邮寄地址**")
                    st.code(selected_row['address'] if pd.notna(selected_row['address']) else "无地址", language="text")

        with col_op2:
            st.subheader("⚡ 快捷修改状态")
            if customer_options:
                st.info(f"当前选中客户：{selected_cust_key}")
                new_status = st.selectbox("将进度修改为：", ["已出刊", "等出刊", "已付全款", "已付定金", "已退款", "已完成"])
                if st.button("确认修改", type="primary"):
                    conn = get_conn()
                    try:
                        with conn.cursor() as cur:
                            cur.execute("UPDATE customers SET progress=%s WHERE id=%s", (new_status, int(selected_row['id'])))
                        conn.commit()
                        st.success("进度修改成功！")
                        st.rerun()
                    except Exception as e:
                        st.error(f"修改失败: {e}")
                    finally:
                        conn.close()

        st.divider()
        st.subheader("📥 导出数据")
        st.markdown("将当前表格中**显示和筛选后的数据**导出为 Excel 文件。")
        
        buffer = io.BytesIO()
        export_df = view.copy()
        with pd.ExcelWriter(buffer, engine='openpyxl') as writer:
            export_df.to_excel(writer, index=False, sheet_name='客户数据')
        
        st.download_button(
            label="导出为 Excel 表格",
            data=buffer.getvalue(),
            file_name=f"客户数据_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            width="stretch"
        )

# ==================== 导入数据 ====================
with tab_import:
    st.subheader("1. 上传 Excel")
    st.info("💡 系统防重复机制：如果【姓名+期刊+成交日期】完全一样，自动跳过。*(注：首次空表导入不做任何查重，全量极速写入)*")
    uploaded = st.file_uploader("点击浏览或拖拽文件到这里 (支持 .xlsx / .xls)", type=["xlsx", "xls"])

    if uploaded:
        try:
            df = pd.read_excel(uploaded, dtype=str, header=1)
            df = df.dropna(how='all')
        except Exception as e:
            st.error(f"读取失败：{e}")
            st.stop()

        st.caption(f"识别到 {len(df)} 行有效数据")
        auto = auto_map(df.columns)
        options = ["不导入"] + list(df.columns)
        mapping = {}

        st.subheader("2. 字段映射 (请核对)")
        cols = st.columns(3)
        for i, (field, label) in enumerate(FIELD_LABELS.items()):
            default = auto.get(field, "不导入")
            idx = options.index(default) if default in options else 0
            with cols[i % 3]:
                selected = st.selectbox(label, options, index=idx, key=f"map_{field}")
                mapping[field] = None if selected == "不导入" else selected

        if st.button("确认导入", type="primary"):
            with st.spinner("正在极速写入云端，请稍候..."):
                result = do_import(df, mapping)
            if result["insert"] > 0 or result["skip"] > 0:
                st.success(f"导入结束！新增 {result['insert']} 条，跳过重复 {result['skip']} 条。")
            else:
                st.warning("没有可导入的数据。")

# ==================== 批量删除/清空 ====================
with tab_manage:
    st.subheader("⚠️ 危险操作区（清理数据）")
    st.markdown("### 1. 批量删除特定记录")
    st.info("输入要删除的 ID（多个 ID 用英文逗号隔开，例如：1, 2, 5）")
    ids_input = st.text_input("输入要删除的客户 ID：")
    if st.button("批量删除选中 ID"):
        if ids_input:
            try:
                ids_to_delete = [int(x.strip()) for x in ids_input.split(",") if x.strip().isdigit()]
                if ids_to_delete:
                    conn = get_conn()
                    with conn.cursor() as cur:
                        cur.execute("DELETE FROM customers WHERE id = ANY(%s)", (ids_to_delete,))
                    conn.commit()
                    conn.close()
                    st.success(f"成功删除了 {len(ids_to_delete)} 条记录！")
                    st.rerun()
            except Exception as e:
                st.error(f"删除失败: {e}")

    st.divider()
    st.markdown("### 2. 一键清空所有数据")
    st.error("⚠️ 极其危险：点击下方按钮会立刻清空云端所有客户数据！")
    confirm = st.checkbox("我确定要清空所有数据。")
    if st.button("💥 彻底清空云端所有数据", disabled=not confirm):
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("TRUNCATE TABLE customers RESTART IDENTITY;")
            conn.commit()
            st.success("云端数据已全部清空！")
            st.rerun()
        except Exception as e:
            st.error(f"清空失败: {e}")
        finally:
            conn.close()

# ==================== 使用说明 ====================
with tab_help:
    st.markdown("""
    ### 使用说明
    1. **数据管理**：可通过上方的“表格排序方式”下拉框，自由控制最新订单显示在顶部还是底部。
    2. **状态高亮**：包含“出刊/结束/完成/邮寄/下证/授权/交付”统一显示为蓝色🔵；退款为红色🔴；其他为绿色🟢。
    3. **导出数据**：一键将当前筛选结果（含 ID）导出为 Excel。
    """)