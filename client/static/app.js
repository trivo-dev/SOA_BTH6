// Giao diện bán hàng. Mọi nghiệp vụ đi qua API của bốn dịch vụ:
// Auth :8000, Product :8001, Order :8002, Report :8003.

const PORTS = { auth: 8000, product: 8001, order: 8002, report: 8003 };
const STATUS = { pending: "Chờ xử lý", completed: "Hoàn thành", canceled: "Đã hủy" };

const $ = (selector, root = document) => root.querySelector(selector);
const view = $("#view"), dialog = $("#dialog");
const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const money = (value) => Number(value).toLocaleString("vi-VN") + " ₫";
const time = (value) => value ? new Date(value).toLocaleString("vi-VN", { dateStyle: "short", timeStyle: "short" }) : "";

let token = sessionStorage.getItem("token");
let cart = new Map();       // product_id -> {id, name, price, stock, quantity}
let customer = { name: "", email: "" };
let tab = "shop";

// ---------------------------------------------------------------- Gọi API

class ApiError extends Error {
  constructor(message, status) { super(message); this.status = status; }
}

function errorText(body, status) {
  // BTH2/3/5 trả {error, details}; Order Service (DRF) trả {detail} hoặc lỗi theo từng trường.
  const flat = (v) => typeof v === "object" && v ? Object.values(v).map(flat).filter(Boolean).join(" ") : String(v ?? "");
  if (body?.error) return [body.error, flat(body.details)].filter(Boolean).join(" ");
  return flat(body?.detail ?? body) || `Lỗi HTTP ${status}`;
}

async function api(service, method, path, body) {
  const headers = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body) headers["Content-Type"] = "application/json";
  let response, data = null;
  try {
    response = await fetch(`/api/${service}${path}`, { method, headers, body: body && JSON.stringify(body) });
  } catch {
    throw new ApiError("Không kết nối được máy chủ giao diện.", 0);
  }
  try { data = await response.json(); } catch { /* phản hồi không phải JSON */ }
  const entry = document.createElement("li");
  entry.textContent = `${method} http://localhost:${PORTS[service]}${path} → ${response.status}`;
  if (!response.ok) entry.className = "fail";
  $("#log-list").prepend(entry);
  $("#log-count").textContent = $("#log-list").children.length;
  if (response.status === 401 && token) {
    signOut("Phiên đăng nhập đã hết hạn hoặc tài khoản vừa đăng nhập ở nơi khác.");
  }
  if (!response.ok) throw new ApiError(errorText(data, response.status), response.status);
  return data;
}

let toastTimer;
function toast(message, bad = false) {
  const box = $("#toast");
  box.textContent = message;
  box.className = bad ? "show bad" : "show";
  // Popover nằm trên cả hộp thoại đang mở.
  if (box.matches(":popover-open")) box.hidePopover();
  box.showPopover();
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { box.hidePopover(); box.className = ""; }, bad ? 7000 : 3500);
}

// Khóa nút trong lúc xử lý để không gửi trùng; hiện lỗi nếu có.
async function run(button, action) {
  if (button) button.disabled = true;
  try { return await action(); }
  catch (error) { console.error(error); toast(error.message, true); }
  finally { if (button) button.disabled = false; }
}

// ---------------------------------------------------------------- Quy trình mua hàng

// API chỉ nhận số lượng tuyệt đối nên đọc tồn kho mới nhất ngay trước khi ghi.
async function changeStock(productId, delta) {
  const product = await api("product", "GET", `/products/${productId}`);
  if (product.quantity + delta < 0) throw new ApiError(`Sản phẩm "${product.name}" chỉ còn ${product.quantity}.`, 400);
  await api("product", "PUT", `/products/${productId}`, { quantity: product.quantity + delta });
}

// Trả hàng về kho; sản phẩm đã bị xóa (404) thì bỏ qua. Trả danh sách id không hoàn được.
async function restoreStock(items) {
  const failed = [];
  for (const item of items) {
    try { await changeStock(item.product_id, item.quantity); }
    catch (error) { if (error.status !== 404) failed.push(item.product_id); }
  }
  return failed;
}

async function checkout() {
  const items = [...cart.values()].map((p) => ({ product_id: p.id, quantity: p.quantity, unit_price: p.price }));
  const order = await api("order", "POST", "/orders", { customer_name: customer.name, customer_email: customer.email });
  const deducted = [];
  try {
    await api("order", "POST", "/order_items", { order_id: order.id, items });
    for (const item of items) {
      await changeStock(item.product_id, -item.quantity);
      deducted.push(item);
    }
  } catch (error) {
    // Một bước lỗi: hoàn lại kho đã trừ và hủy đơn để không còn đơn dở dang.
    const failed = await restoreStock(deducted);
    const canceled = await api("order", "PUT", `/orders/${order.id}`, { status: "canceled" }).then(() => true, () => false);
    let message = `${error.message} ${canceled ? `Đơn #${order.id} đã được hủy.` : `Chưa hủy được đơn #${order.id}, hãy hủy trong mục Đơn hàng.`}`;
    if (failed.length) message += ` Chưa hoàn được kho cho sản phẩm: ${failed.join(", ")}.`;
    throw new ApiError(message, error.status);
  }
  return order.id;
}

async function cancelOrder(order) {
  await api("order", "PUT", `/orders/${order.id}`, { status: "canceled" });
  const failed = await restoreStock(order.items);
  if (failed.length) throw new ApiError(`Đã hủy đơn nhưng chưa hoàn được kho cho sản phẩm: ${failed.join(", ")}. Hãy sửa trong Kho sản phẩm.`, 0);
}

async function createReports(order, costs) {
  const body = {
    order_id: order.id,
    items: order.items.map((i) => ({
      product_id: i.product_id, total_sold: i.quantity, revenue: Number(i.unit_price), cost: costs[i.product_id],
    })),
  };
  await api("report", "POST", "/reports/orders", body);
  await api("report", "POST", "/reports/products", body);
}

// ---------------------------------------------------------------- Màn hình

async function shopView() {
  const { products } = await api("product", "GET", "/products");
  // Cập nhật giá và tồn kho mới nhất cho giỏ hàng.
  const latest = new Map(products.map((p) => [p.id, p]));
  for (const [id, line] of cart) {
    const p = latest.get(id);
    if (!p || p.quantity === 0) cart.delete(id);
    else Object.assign(line, { name: p.name, price: p.price, stock: p.quantity, quantity: Math.min(line.quantity, p.quantity) });
  }
  return () => {
    view.innerHTML = `
      <h1>Chọn sản phẩm</h1>
      <div class="shop">
        <div class="products">${products.map((p) => `
          <article class="card product">
            <h2>${esc(p.name)}</h2>
            <p class="muted">${esc(p.description)}</p>
            <span class="price">${money(p.price)}</span>
            <p class="muted">${p.quantity ? `Còn ${p.quantity}` : "Hết hàng"}</p>
            <button data-add="${p.id}" ${p.quantity ? "" : "disabled"}>Thêm vào giỏ</button>
          </article>`).join("") || "<p>Chưa có sản phẩm. Thêm ở mục Kho sản phẩm.</p>"}
        </div>
        <form class="card cart" id="cart"></form>
      </div>`;
    drawCart();
    view.querySelectorAll("[data-add]").forEach((button) => button.addEventListener("click", () => {
      const p = latest.get(Number(button.dataset.add));
      const line = cart.get(p.id) ?? { id: p.id, name: p.name, price: p.price, stock: p.quantity, quantity: 0 };
      if (line.quantity >= p.quantity) return toast(`"${p.name}" chỉ còn ${p.quantity} sản phẩm.`, true);
      line.quantity += 1;
      cart.set(p.id, line);
      drawCart();
    }));
  };
}

function drawCart() {
  const form = $("#cart"), lines = [...cart.values()];
  form.innerHTML = `
    <h2>Giỏ hàng</h2>
    ${lines.map((l) => `
      <div class="line">
        <span>${esc(l.name)}<small>${money(l.price)}</small></span>
        <input type="number" min="1" max="${l.stock}" value="${l.quantity}" data-qty="${l.id}" aria-label="Số lượng ${esc(l.name)}" required>
        <button type="button" data-remove="${l.id}" aria-label="Bỏ ${esc(l.name)}">✕</button>
      </div>`).join("") || '<p class="muted">Chưa có sản phẩm nào.</p>'}
    <div class="total"><span>Tổng tiền</span><span id="cart-total"></span></div>
    <label>Tên khách hàng <input name="name" maxlength="255" value="${esc(customer.name)}" required></label>
    <label>Email <input name="email" type="email" maxlength="255" value="${esc(customer.email)}" required></label>
    <button class="primary" ${lines.length ? "" : "disabled"}>Đặt hàng</button>`;
  const showTotal = () => {
    $("#cart-total").textContent = money([...cart.values()].reduce((sum, l) => sum + l.price * l.quantity, 0));
  };
  showTotal();
  form.oninput = (event) => {
    const { qty } = event.target.dataset;
    if (qty) {
      const value = event.target.valueAsNumber;
      if (Number.isInteger(value) && value > 0) cart.get(Number(qty)).quantity = value;
      showTotal();
    } else customer[event.target.name] = event.target.value;
  };
  form.onclick = (event) => {
    const id = event.target.dataset.remove;
    if (id) { cart.delete(Number(id)); drawCart(); }
  };
  form.onsubmit = (event) => {
    event.preventDefault();
    run($(".primary", form), async () => {
      try {
        const id = await checkout();
        cart = new Map();
        toast(`Đặt hàng thành công. Mã đơn #${id}.`);
        await open("orders");
      } catch (error) {
        if (token) await open("shop"); // tải lại giá và tồn kho mới
        throw error;
      }
    });
  };
}

async function ordersView() {
  const [{ orders }, reports] = await Promise.all([
    api("order", "GET", "/orders"),
    api("report", "GET", "/reports/orders").catch((error) => { toast(error.message, true); return null; }),
  ]);
  const reported = new Set(reports?.orders.map((r) => r.order_id));
  return () => {
    view.innerHTML = `
      <h1>Đơn hàng</h1>
      <div class="scroll"><table>
        <thead><tr><th>Mã</th><th>Khách hàng</th><th>Sản phẩm</th><th class="num">Tổng tiền</th><th>Ngày đặt</th><th>Trạng thái</th><th></th></tr></thead>
        <tbody>${orders.map((o) => `
          <tr>
            <td>#${o.id}</td>
            <td>${esc(o.customer_name)}<br><span class="muted">${esc(o.customer_email)}</span></td>
            <td>${o.items.map((i) => `${esc(i.product_name)} × ${i.quantity}`).join("<br>") || '<span class="muted">Không có</span>'}</td>
            <td class="num">${money(o.total_amount)}</td>
            <td>${time(o.created_at)}</td>
            <td class="status ${o.status}">${STATUS[o.status]}</td>
            <td><div class="actions">${
              o.status === "pending" ? `
                <button class="primary" data-act="complete" data-id="${o.id}" ${o.items.length ? "" : "disabled"}>Đã thanh toán và giao</button>
                <button class="danger" data-act="cancel" data-id="${o.id}">Hủy đơn</button>`
              : o.status === "completed" && reports ? (reported.has(o.id)
                ? `<button data-act="detail" data-id="${o.id}">Xem báo cáo</button>`
                : `<button class="primary" data-act="report" data-id="${o.id}">Tạo báo cáo</button>`) : ""
            }</div></td>
          </tr>`).join("") || '<tr><td colspan="7">Chưa có đơn hàng nào.</td></tr>'}</tbody>
      </table></div>`;
    const actions = {
      complete: async (order) => {
        await api("order", "PUT", `/orders/${order.id}`, { status: "completed" });
        toast(`Đơn #${order.id} đã hoàn thành.`);
        await open("orders");
        await reportDialog(order);
      },
      cancel: async (order) => {
        if (!confirm(`Hủy đơn #${order.id} và trả hàng về kho?`)) return;
        try { await cancelOrder(order); toast(`Đã hủy đơn #${order.id}, hàng đã về kho.`); }
        finally { if (token) await open("orders"); }
      },
      report: reportDialog,
      detail: (order) => orderDetail(order.id),
    };
    view.querySelectorAll("[data-act]").forEach((button) => button.addEventListener("click", () =>
      run(button, () => actions[button.dataset.act](orders.find((o) => o.id === Number(button.dataset.id))))));
  };
}

async function reportDialog(order) {
  const { costs } = await api("report", "GET", "/reports/costs");
  const known = new Map(costs.map((c) => [c.product_id, c.cost_price]));
  showDialog(`
    <form id="report-form">
      <h2>Tạo báo cáo cho đơn #${order.id}</h2>
      <p class="muted">Nhập giá gốc một sản phẩm để tính lợi nhuận.</p>
      <div class="scroll"><table>
        <thead><tr><th>Sản phẩm</th><th class="num">Đã bán</th><th class="num">Giá bán</th><th class="num">Giá gốc</th></tr></thead>
        <tbody>${order.items.map((i) => `
          <tr><td>${esc(i.product_name)}</td><td class="num">${i.quantity}</td><td class="num">${money(i.unit_price)}</td>
          <td><input type="number" min="0" max="9999999999" step="0.01" name="${i.product_id}" value="${known.get(i.product_id) ?? ""}" aria-label="Giá gốc ${esc(i.product_name)}" required></td></tr>`).join("")}</tbody>
      </table></div>
      <footer><button type="button" data-close>Để sau</button><button class="primary">Tạo báo cáo</button></footer>
    </form>`);
  $("#report-form").onsubmit = (event) => {
    event.preventDefault();
    const values = Object.fromEntries([...new FormData(event.target)].map(([id, value]) => [id, Number(value)]));
    run($(".primary", event.target), async () => {
      await createReports(order, values);
      dialog.close();
      toast(`Đã tạo báo cáo cho đơn #${order.id}.`);
      await open("reports");
    });
  };
}

async function reportsView() {
  const [{ orders }, { products }] = await Promise.all([
    api("report", "GET", "/reports/orders"), api("report", "GET", "/reports/products"),
  ]);
  const sum = (key) => orders.reduce((total, o) => total + o[key], 0);
  return () => {
    view.innerHTML = `
      <h1>Thống kê bán hàng</h1>
      <div class="kpis">
        <div class="card"><span>Đơn đã bán</span><b>${orders.length}</b></div>
        <div class="card"><span>Doanh thu</span><b>${money(sum("revenue"))}</b></div>
        <div class="card"><span>Giá gốc hàng bán</span><b>${money(sum("cost"))}</b></div>
        <div class="card"><span>Lợi nhuận</span><b>${money(sum("profit"))}</b></div>
      </div>
      <section class="block"><h2>Theo đơn hàng</h2><div class="scroll"><table>
        <thead><tr><th>Mã</th><th>Khách hàng</th><th>Ngày đặt</th><th class="num">Số lượng</th><th class="num">Doanh thu</th><th class="num">Giá gốc</th><th class="num">Lợi nhuận</th><th></th></tr></thead>
        <tbody>${orders.map((o) => `
          <tr><td>#${o.order_id}</td><td>${esc(o.customer_name)}</td><td>${time(o.ordered_at)}</td><td class="num">${o.quantity}</td>
          <td class="num">${money(o.revenue)}</td><td class="num">${money(o.cost)}</td><td class="num">${money(o.profit)}</td>
          <td><button data-order="${o.order_id}">Chi tiết</button></td></tr>`).join("") || '<tr><td colspan="8">Chưa có báo cáo. Hoàn thành một đơn hàng rồi tạo báo cáo.</td></tr>'}</tbody>
      </table></div></section>
      <section class="block"><h2>Theo sản phẩm</h2><div class="scroll"><table>
        <thead><tr><th>Sản phẩm</th><th class="num">Đã bán</th><th class="num">Tồn kho lúc báo cáo</th><th class="num">Doanh thu</th><th class="num">Giá gốc</th><th class="num">Lợi nhuận</th><th></th></tr></thead>
        <tbody>${products.map((p) => `
          <tr><td>${esc(p.name)}</td><td class="num">${p.sold_quantity}</td><td class="num">${p.stock_quantity}</td>
          <td class="num">${money(p.revenue)}</td><td class="num">${money(p.cost)}</td><td class="num">${money(p.profit)}</td>
          <td><button data-product="${p.product_id}">Chi tiết</button></td></tr>`).join("") || '<tr><td colspan="7">Chưa có báo cáo.</td></tr>'}</tbody>
      </table></div></section>`;
    view.querySelectorAll("[data-order]").forEach((b) => b.addEventListener("click", () => run(b, () => orderDetail(b.dataset.order))));
    view.querySelectorAll("[data-product]").forEach((b) => b.addEventListener("click", () => run(b, () => productDetail(b.dataset.product))));
  };
}

function detailTable(title, firstColumn, rows, total) {
  showDialog(`
    <h2>${esc(title)}</h2>
    <div class="scroll"><table>
      <thead><tr><th>${firstColumn}</th><th class="num">Số lượng</th><th class="num">Giá bán</th><th class="num">Doanh thu</th><th class="num">Giá gốc</th><th class="num">Lợi nhuận</th></tr></thead>
      <tbody>${rows.map((r) => `<tr><td>${esc(r.label)}</td><td class="num">${r.quantity}</td><td class="num">${money(r.unit_price)}</td>
        <td class="num">${money(r.revenue)}</td><td class="num">${money(r.cost)}</td><td class="num">${money(r.profit)}</td></tr>`).join("")}</tbody>
      <tfoot><tr><th>Tổng</th><td></td><td></td><td class="num">${money(total.revenue)}</td><td class="num">${money(total.cost)}</td><td class="num"><b>${money(total.profit)}</b></td></tr></tfoot>
    </table></div>
    <footer><button data-close>Đóng</button></footer>`);
}

async function orderDetail(id) {
  const report = await api("report", "GET", `/reports/orders/${id}`);
  detailTable(`Đơn #${report.order_id}, khách hàng ${report.customer_name}`, "Sản phẩm",
    report.items.map((i) => ({ ...i, label: i.product_name })), report);
}

async function productDetail(id) {
  const report = await api("report", "GET", `/reports/products/${id}`);
  detailTable(report.name, "Đơn hàng", report.orders.map((o) => ({ ...o, label: `#${o.order_id} ${o.customer_name}` })), report);
}

async function manageView() {
  const { products } = await api("product", "GET", "/products");
  return () => {
    view.innerHTML = `
      <div class="bar"><h1>Kho sản phẩm</h1><button class="primary" id="new">Thêm sản phẩm</button></div>
      <div class="scroll"><table>
        <thead><tr><th>Mã</th><th>Tên</th><th class="num">Giá bán</th><th class="num">Tồn kho</th><th></th></tr></thead>
        <tbody>${products.map((p) => `
          <tr><td>${p.id}</td><td>${esc(p.name)}<br><span class="muted">${esc(p.description)}</span></td><td class="num">${money(p.price)}</td><td class="num">${p.quantity}</td>
          <td><button data-edit="${p.id}">Sửa</button></td></tr>`).join("") || '<tr><td colspan="5">Chưa có sản phẩm.</td></tr>'}</tbody>
      </table></div>`;
    $("#new").onclick = () => productDialog();
    view.querySelectorAll("[data-edit]").forEach((b) => b.addEventListener("click", () => productDialog(products.find((p) => p.id === Number(b.dataset.edit)))));
  };
}

function productDialog(product) {
  showDialog(`
    <form id="product-form">
      <h2>${product ? "Sửa sản phẩm" : "Thêm sản phẩm"}</h2>
      <label>Tên <input name="name" maxlength="255" value="${esc(product?.name)}" required></label>
      <label>Mô tả <textarea name="description" rows="2">${esc(product?.description)}</textarea></label>
      <label>Giá bán <input name="price" type="number" min="0" max="99999999.99" step="0.01" value="${product?.price ?? ""}" required></label>
      <label>Tồn kho <input name="quantity" type="number" min="0" max="2147483647" step="1" value="${product?.quantity ?? ""}" required></label>
      <footer><button type="button" data-close>Bỏ qua</button><button class="primary">Lưu</button></footer>
    </form>`);
  $("#product-form").onsubmit = (event) => {
    event.preventDefault();
    const { name, description, price, quantity } = Object.fromEntries(new FormData(event.target));
    const body = { name, description, price: Number(price), quantity: Number(quantity) };
    // Khi sửa chỉ gửi trường đã đổi, tránh ghi đè tồn kho vừa thay đổi do có đơn mới.
    if (product) for (const key of Object.keys(body)) if (body[key] === product[key]) delete body[key];
    if (product && !Object.keys(body).length) return dialog.close();
    run($(".primary", event.target), async () => {
      await api("product", product ? "PUT" : "POST", product ? `/products/${product.id}` : "/products", body);
      dialog.close();
      toast("Đã lưu sản phẩm.");
      await open("manage");
    });
  };
}

// ---------------------------------------------------------------- Khung ứng dụng

function showDialog(html) {
  dialog.innerHTML = html;
  dialog.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", () => dialog.close()));
  if (!dialog.open) dialog.showModal();
}

const VIEWS = { shop: shopView, orders: ordersView, reports: reportsView, manage: manageView };

async function open(name) {
  if (tab !== name) view.innerHTML = '<p class="muted">Đang tải…</p>';
  tab = name;
  document.querySelectorAll("nav button").forEach((b) => b.toggleAttribute("aria-current", b.dataset.tab === name));
  try {
    const draw = await VIEWS[name]();
    if (tab === name && token) draw(); // bỏ kết quả cũ nếu người dùng đã chuyển mục
  } catch (error) {
    if (tab === name && token) {
      view.innerHTML = `<div class="card"><p class="error">${esc(error.message)}</p><button id="retry">Thử lại</button></div>`;
      $("#retry").onclick = () => open(name);
    }
  }
}

function signOut(message = "") {
  token = null;
  sessionStorage.removeItem("token");
  cart = new Map();
  customer = { name: "", email: "" };
  if (dialog.open) dialog.close();
  view.innerHTML = "";
  $("#app").hidden = true;
  $("#login").hidden = false;
  $("#login-error").textContent = message;
}

function start() {
  $("#login").hidden = true;
  $("#app").hidden = false;
  open("shop");
}

$("#login-form").onsubmit = (event) => {
  event.preventDefault();
  const form = event.target;
  $("#login-error").textContent = "";
  run($("button", form), async () => {
    // Auth Service (bài 2) nhận mật khẩu ở dạng Base64 của chuỗi UTF-8.
    const password = btoa(String.fromCharCode(...new TextEncoder().encode(form.password.value)));
    try {
      ({ token } = await api("auth", "POST", "/", { userName: form.userName.value, password }));
    } catch (error) {
      $("#login-error").textContent = error.message;
      return;
    }
    sessionStorage.setItem("token", token);
    form.reset();
    start();
  });
};
$("#logout").onclick = () => signOut();
$("nav").onclick = (event) => { if (event.target.dataset.tab) open(event.target.dataset.tab); };

if (token) start(); else signOut();
