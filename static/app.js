const $ = (s, root=document) => root.querySelector(s);
const feed = $('#feed');
const authDialog = $('#authDialog');
let currentUser = null;
let authMode = 'login';

async function api(path, options={}) {
  const response = await fetch(path, {credentials:'same-origin', ...options, headers:{'Content-Type':'application/json', ...(options.headers||{})}});
  let data;
  try { data = await response.json(); } catch { data = {error:'server_response_invalid'}; }
  if (!response.ok) throw new Error(data.error || `http_${response.status}`);
  return data;
}
function showMessage(node, message, error=false) { node.textContent=message; node.classList.toggle('error',error); }
function readableError(code) {
  return ({email_already_registered:'Этот email уже зарегистрирован.',invalid_credentials:'Неверный email или пароль.',invalid_email:'Проверь email.',username_2_to_40_password_min_10:'Имя: 2–40 символов, пароль: минимум 10.',already_voted:'Ты уже оценивал эту шутку.',joke_not_found:'Шутка не найдена.',comment_length_1_to_300:'Комментарий должен быть до 300 символов.'})[code] || 'Не удалось выполнить действие. Попробуй ещё раз.';
}
function updateUser(user) {
  currentUser=user;
  $('#userLabel').textContent=user ? user.username : 'Гость';
  $('#authOpen').classList.toggle('hidden',!!user);
  $('#logout').classList.toggle('hidden',!user);
  $('#authorHint').textContent=user ? `Автор: ${user.username}` : 'Автор: Николай';
}
async function loadMe() { try { const data=await api('/api/me'); updateUser(data.user); } catch { updateUser(null); } }
async function loadStats() {
  try { const s=await api('/api/stats'); $('#statJokes').textContent=s.jokes; $('#statVotes').textContent=s.votes; $('#statAverage').textContent=s.average ?? '—'; } catch {}
}
function addComment(list, text) { const p=document.createElement('p'); p.className='comment'; p.textContent=text; list.append(p); }
function renderJoke(joke) {
  const node=$('#jokeTemplate').content.firstElementChild.cloneNode(true);
  $('.author',node).textContent=joke.author;
  $('time',node).textContent=new Date(joke.createdAt*1000).toLocaleString('ru-RU',{dateStyle:'short',timeStyle:'short'});
  $('.joke-text',node).textContent=joke.text;
  $('.average',node).textContent=joke.average ?? '—';
  $('.vote-count',node).textContent=`${joke.votes} оценок`;
  const scores=$('.score-buttons',node);
  for(let n=1;n<=10;n++) { const b=document.createElement('button'); b.type='button'; b.textContent=n; b.disabled=joke.voted; b.addEventListener('click',async()=>{b.disabled=true;try{await api(`/api/jokes/${joke.id}/vote`,{method:'POST',body:JSON.stringify({score:n})});await refresh();}catch(e){showMessage($('.card-message',node),readableError(e.message),true);b.disabled=false;}});scores.append(b); }
  if(joke.voted) $('.rating-caption',node).textContent='ТЫ УЖЕ ОЦЕНИЛ';
  const comments=$('.comments-list',node); (joke.comments||[]).slice().reverse().forEach(c=>addComment(comments,c.text));
  $('.comment-form',node).addEventListener('submit',async e=>{e.preventDefault();const input=$('input',e.currentTarget);const text=input.value.trim();if(!text)return;const button=$('button',e.currentTarget);button.disabled=true;try{await api(`/api/jokes/${joke.id}/comments`,{method:'POST',body:JSON.stringify({text})});addComment(comments,text);input.value='';showMessage($('.card-message',node),'Комментарий добавлен.');}catch(err){showMessage($('.card-message',node),readableError(err.message),true);}finally{button.disabled=false;}});
  return node;
}
async function refresh() {
  feed.innerHTML='<div class="loading">Загружаем шутки…</div>';
  try { const data=await api('/api/jokes');feed.replaceChildren();if(!data.items.length){feed.innerHTML='<div class="loading">Пока шуток нет. Будь первым!</div>';return;}data.items.forEach(j=>feed.append(renderJoke(j)));await loadStats(); }
  catch(e){feed.innerHTML='<div class="loading">Не удалось загрузить шутки. Обнови страницу.</div>';}
}
function setAuthMode(mode) {
  authMode=mode;const registering=mode==='register';
  $('#authTitle').textContent=registering?'Регистрация':'Войти';
  $('#authSubmit').textContent=registering?'Создать аккаунт':'Войти';
  $('#username').classList.toggle('hidden',!registering);$('#nameLabel').classList.toggle('hidden',!registering);
  $('#username').required=registering;$('#password').autocomplete=registering?'new-password':'current-password';
  $('#loginTab').classList.toggle('active',!registering);$('#registerTab').classList.toggle('active',registering);
  showMessage($('#authMessage'),'');
}
$('#authOpen').addEventListener('click',()=>{setAuthMode('login');authDialog.showModal();});
$('#loginTab').addEventListener('click',()=>setAuthMode('login'));
$('#registerTab').addEventListener('click',()=>setAuthMode('register'));
$('#authForm').addEventListener('submit',async e=>{e.preventDefault();const button=$('#authSubmit');button.disabled=true;const payload={email:$('#email').value.trim(),password:$('#password').value};if(authMode==='register')payload.username=$('#username').value.trim();try{const result=await api(authMode==='register'?'/api/register':'/api/login',{method:'POST',body:JSON.stringify(payload)});updateUser(result.user);authDialog.close();$('#authForm').reset();await refresh();}catch(err){showMessage($('#authMessage'),readableError(err.message),true);}finally{button.disabled=false;}});
$('#logout').addEventListener('click',async()=>{try{await api('/api/logout',{method:'POST',body:'{}'});updateUser(null);await refresh();}catch{}});
$('#jokeForm').addEventListener('submit',async e=>{e.preventDefault();const button=$('button[type="submit"]',e.currentTarget);button.disabled=true;try{await api('/api/jokes',{method:'POST',body:JSON.stringify({text:$('#jokeText').value})});$('#jokeText').value='';showMessage($('#composeMessage'),'Шутка опубликована!');await refresh();}catch(err){showMessage($('#composeMessage'),readableError(err.message),true);}finally{button.disabled=false;}});
$('#refresh').addEventListener('click',refresh);
(async()=>{await loadMe();await refresh();})();
