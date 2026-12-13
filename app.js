(() => {
const API = (window.FIERCY_CONFIG?.API_BASE || "/api/v1").replace(/\/$/,"");
const $ = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];
let allItems = [], activeType = "all", csrfToken = "", adminUser = "";
const labels = {modpack:"СБОРКА",mod:"МОД",resourcepack:"РЕСУРСПАК",shader:"ШЕЙДЕР",map:"КАРТА",config:"КОНФИГ"};
const esc = s => String(s ?? "").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
async function api(path, options={}) {
  const headers = new Headers(options.headers || {});
  if (options.body && !(options.body instanceof FormData)) headers.set("Content-Type","application/json");
  if (csrfToken && !["GET","HEAD"].includes((options.method||"GET").toUpperCase())) headers.set("X-CSRF-Token",csrfToken);
  const response = await fetch(API+path,{...options,headers,credentials:"include"});
  const data = await response.json().catch(()=>({detail:response.statusText}));
  if (!response.ok) throw new Error(data.detail || `Ошибка API: ${response.status}`);
  return data;
}
function toast(message){const el=$("#toast");el.textContent=message;el.classList.add("show");setTimeout(()=>el.classList.remove("show"),2800)}
function renderCards(items){
 const grid=$("#catalogGrid");
 if(!items.length){grid.innerHTML='<div class="empty-state">По этому запросу ничего не найдено.</div>';$("#catalogCount").textContent="0 материалов";return}
 grid.innerHTML=items.map(x=>`<article class="content-card" data-slug="${esc(x.slug)}"><div class="card-cover">${x.icon_url?`<img loading="lazy" src="${esc(x.icon_url)}" alt="">`:`<span class="cover-letter">${esc((x.title||"F")[0].toUpperCase())}</span>`}<span class="card-type">${esc(labels[x.type]||x.type)}</span></div><div class="card-body"><div class="card-title-row"><h3 class="card-title">${esc(x.title)}</h3><span class="card-version">${esc(x.latest_version||x.version||"")}</span></div><p class="card-description">${esc(x.description||"Описание скоро появится.")}</p><div class="card-meta"><span>${esc(x.minecraft_version||"Minecraft")}${x.loader?" · "+esc(x.loader):""}</span><span>FIERCY ↗</span></div></div></article>`).join("");
 $("#catalogCount").textContent=`Показано ${items.length} материалов`;
}
function applyFilters(){const q=$("#searchInput").value.trim().toLowerCase();renderCards(allItems.filter(x=>(activeType==="all"||x.type===activeType)&&(!q||`${x.title} ${x.description} ${x.slug}`.toLowerCase().includes(q))))}
async function loadCatalog(){
 $("#catalogGrid").innerHTML='<div class="empty-state"><div class="loader"></div><span>Загружаем каталог Fiercy…</span></div>';
 try{const data=await api("/catalog?limit=100");allItems=data.items||[];applyFilters();
  $("#statPacks").textContent=allItems.filter(x=>x.type==="modpack").length;
  $("#statMods").textContent=allItems.filter(x=>x.type==="mod").length;
  $("#statResources").textContent=allItems.filter(x=>["resourcepack","shader","map"].includes(x.type)).length;
 }catch(e){$("#catalogGrid").innerHTML=`<div class="empty-state">API пока не подключён. Каталог появится после запуска Fiercy API.<br>${esc(e.message)}</div>`;$("#catalogCount").textContent="Нет соединения с API";$("#statPacks").textContent=$("#statMods").textContent=$("#statResources").textContent="—"}
}
$("#filters").addEventListener("click",e=>{const b=e.target.closest("[data-type]");if(!b)return;activeType=b.dataset.type;$$(".filter").forEach(x=>x.classList.toggle("active",x===b));applyFilters()});
$("#searchInput").addEventListener("input",applyFilters);$("#retryCatalog").addEventListener("click",loadCatalog);
$("#mobileMenu").addEventListener("click",()=>$(".main-nav").classList.toggle("open"));
$$(".main-nav a").forEach(a=>a.addEventListener("click",()=>$(".main-nav").classList.remove("open")));
function openAdmin(){ $("#adminModal").hidden=false; history.replaceState(null,"",location.pathname+location.search+"#admin"); checkSession(); }
function closeAdmin(){ $("#adminModal").hidden=true; history.replaceState(null,"",location.pathname+location.search+"#home"); }
$("#closeAdmin").addEventListener("click",closeAdmin);$("#adminModal").addEventListener("click",e=>{if(e.target.id==="adminModal")closeAdmin()});
$$(".admin-entry").forEach(a=>a.addEventListener("click",e=>{e.preventDefault();openAdmin()}));
if(location.hash==="#admin")openAdmin();
async function checkSession(){try{const d=await api("/admin/session");csrfToken=d.csrf_token;adminUser=d.username;showAdmin(true);await loadAdminItems()}catch{showAdmin(false)}}
function showAdmin(on){$("#adminLogin").hidden=on;$("#adminPanel").hidden=!on;$("#adminIdentity").textContent=adminUser?`Выполнен вход: ${adminUser}`:"Администратор"}
$("#loginForm").addEventListener("submit",async e=>{e.preventDefault();$("#loginError").textContent="";const fd=new FormData(e.target);try{const d=await api("/admin/login",{method:"POST",body:JSON.stringify({username:fd.get("username"),password:fd.get("password")})});csrfToken=d.csrf_token;adminUser=d.username;showAdmin(true);e.target.reset();await loadAdminItems()}catch(err){$("#loginError").textContent=err.message}});
$("#logoutButton").addEventListener("click",async()=>{try{await api("/admin/logout",{method:"POST",body:"{}"})}catch{}csrfToken="";adminUser="";showAdmin(false);toast("Вы вышли из панели")});
$$("[data-admin-tab]").forEach(b=>b.addEventListener("click",()=>{$$("[data-admin-tab]").forEach(x=>x.classList.toggle("active",x===b));$("#adminItems").hidden=b.dataset.adminTab!=="items";$("#createForm").hidden=b.dataset.adminTab!=="create"}));
async function loadAdminItems(){try{const d=await api("/admin/items");$("#adminItems").innerHTML=(d.items||[]).map(x=>`<div class="admin-row"><div><b>${esc(x.title)}</b><small>${esc(x.type)} · ${esc(x.slug)} · ${esc(x.latest_version||"без версии")}</small></div><button data-upload="${x.id}">Загрузить файлы</button><button data-publish="${x.id}">Опубликовать</button><button class="danger" data-delete="${x.id}">Удалить</button></div>`).join("")||"<p>Материалов пока нет.</p>"}catch(e){$("#adminItems").textContent=e.message}}
$("#adminItems").addEventListener("click",async e=>{
 const pub=e.target.closest("[data-publish]"),del=e.target.closest("[data-delete]"),up=e.target.closest("[data-upload]");
 try{
  if(up){
   const items=(await api("/admin/items")).items;const item=items.find(x=>x.id===Number(up.dataset.upload));
   const version=prompt("Версия, к которой загрузить файлы:",item?.version||"1.0.0");if(!version)return;
   const picker=document.createElement("input");picker.type="file";picker.multiple=true;picker.webkitdirectory=true;
   picker.onchange=async()=>{
    if(!picker.files.length)return;let done=0;
    for(const file of picker.files){
     const relative=file.webkitRelativePath.split("/").slice(1).join("/")||file.name;
     const form=new FormData();form.append("version",version);form.append("relative_path",relative);form.append("upload",file,file.name);
     try{await api(`/admin/items/${up.dataset.upload}/files`,{method:"POST",body:form});done++}catch(err){toast(`${relative}: ${err.message}`)}
    }
    toast(`Загружено файлов: ${done}/${picker.files.length}`);await loadAdminItems();
   };
   picker.click();return;
  }
  if(pub){const item=(await api("/admin/items")).items.find(x=>x.id===Number(pub.dataset.publish));const version=prompt("Версия для публикации:",item?.version||"1.0.0");if(!version)return;const changelog=prompt("Что изменилось?","Обновление контента")||"";await api(`/admin/items/${pub.dataset.publish}/publish`,{method:"POST",body:JSON.stringify({version,changelog})});toast("Версия опубликована")}
  if(del&&confirm("Удалить материал из каталога? Файлы останутся в хранилище.")){await api(`/admin/items/${del.dataset.delete}`,{method:"DELETE"});toast("Материал удалён")}
  await loadAdminItems();await loadCatalog()
 }catch(err){toast(err.message)}
});
$("#createForm").addEventListener("submit",async e=>{e.preventDefault();$("#createError").textContent="";const f=new FormData(e.target);const payload=Object.fromEntries(f.entries());try{await api("/admin/items",{method:"POST",body:JSON.stringify(payload)});e.target.reset();toast("Материал создан");$$("[data-admin-tab]").find(x=>x.dataset.adminTab==="items").click();await loadAdminItems();await loadCatalog()}catch(err){$("#createError").textContent=err.message}});
loadCatalog();
})();