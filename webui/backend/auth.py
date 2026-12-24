# -*- coding: utf-8 -*-
"""AtomFlow 登录与连接会话管理。

* 密码仅经 DPAPI（Export-Clixml）保存于该服务器独立目录；未勾选「记住密码」时密码只保留在后端进程内存。
* 每台服务器独立保存并校验主机指纹；首次连接返回指纹由前端人工确认后才写入并继续验证。
* 不向浏览器返回密码；所有远端探测/校验走 hf_web.ps1 白名单动作（probe / verify / save_cred）。
* 自动登录：启动时若当前服务器开启自动登录且已有 DPAPI 凭据与已信任指纹，则验证连接成功后直接进入主界面。
* 离线进入：仅允许本地历史/结果相关接口。
"""
import base64
import hashlib
import os
import re
import threading
import time

import profiles


def _b64(s):
    return base64.b64encode(str(s).encode('utf-8')).decode('ascii')


def _mock_mode():
    v = os.environ.get('HF_WEB_MOCK', '')
    if v in ('1', 'true', 'True'):
        return True
    try:
        wd = os.environ.get('HF_WEB_DATA')
        p = (profiles.Path(wd) if wd else profiles.Path(__file__).resolve().parent.parent / 'data') / 'settings.json'
        if p.exists():
            j = profiles.json.loads(p.read_text(encoding='utf-8'))
            return bool(j.get('mock'))
    except Exception:
        pass
    return False


def _mock_fp(text):
    h = hashlib.sha256(('atomflow-mock|' + text).encode('utf-8')).hexdigest().upper()
    return ':'.join(h[i:i + 2] for i in range(0, 64, 2))


def _clean_err(msg):
    s = str(msg or '').strip()
    s = re.sub(r'\s+', ' ', s)
    return s[:400]


def classify_error(msg, host='', port=''):
    """把 .NET / SSH.NET 的连接错误转为具体中文原因。"""
    raw = _clean_err(msg)
    low = raw.lower()
    target = ('%s:%s' % (host, port)) if host else '服务器'
    if 'hostkey_mismatch' in low or 'host key' in low and 'mismatch' in low:
        return '主机指纹不匹配，已拒绝连接'
    if ('authentication' in low or 'permission denied' in low or 'auth method' in low
            or 'bad username' in low or 'password' in low and 'fail' in low or '认证失败' in raw):
        return '认证失败：用户名或密码错误'
    if 'connection refused' in low or 'actively refused' in low:
        return '连接失败：%s 拒绝连接（SSH 服务未开启或端口错误）' % target
    if 'timed out' in low or 'timeout' in low or 'timeout' in low:
        return '连接失败：连接 %s 超时（请检查地址、端口或校园网/VPN 是否连通）' % target
    if ('no such host' in low or 'host not found' in low or 'name or service' in low
            or 'nodename nor servname' in low or 'getaddrinfo' in low or 'resolve' in low):
        return '连接失败：无法解析服务器地址 %s' % (host or '')
    if ('no route' in low or 'network is unreachable' in low or 'network unreachable' in low
            or 'unreachable' in low or 'socket' in low or 'connection' in low):
        return '连接失败：无法连接 %s（网络不可达或服务器不可用）：%s' % (target, raw[:160])
    return raw or '连接失败'


def _parse_who(out):
    lines = [ln.strip() for ln in str(out or '').splitlines() if ln.strip()]
    info = {'hostname': lines[0] if len(lines) > 0 else '', 'whoami': lines[1] if len(lines) > 1 else '',
            'date': lines[2] if len(lines) > 2 else '', 'raw': str(out or '').strip()[:600]}
    return info


class AuthManager:
    def __init__(self):
        self._lock = threading.RLock()
        self.logged_in = False
        self.offline = False
        self.profile_id = ''
        self.host_info = {}
        self.session_pwd = {}       # profile_id -> 明文（仅进程内存；未勾选记住密码时使用）
        self.session_jump_pwd = {}
        self.last_error = ''

    # ---------------- 基础状态 ----------------
    def is_mock(self):
        return _mock_mode()

    def _active(self):
        return profiles.active_profile()

    def _set_profile_patch(self, pid, patch):
        return profiles.update_profile_fields(pid, patch)

    def session_env(self):
        """供 ps_bridge 构造子进程环境：未持久化密码通过环境变量传入（不落盘、不进命令行）。"""
        env = {}
        with self._lock:
            p = profiles.active_profile()
            if p:
                pid = p['id']
                if pid in self.session_pwd and self.session_pwd[pid]:
                    env['HF_LOGIN_PWD_B64'] = _b64(self.session_pwd[pid])
                if pid in self.session_jump_pwd and self.session_jump_pwd[pid]:
                    env['HF_JUMP_PWD_B64'] = _b64(self.session_jump_pwd[pid])
        return env

    def state(self):
        with self._lock:
            p = self._active()
            pub = profiles.public_profile(p) if p else None
            auto_avail = False
            if p:
                has_cred = profiles.has_cred(p['id'], p)
                has_fp = bool(profiles.get_fingerprint(p['id'], p))
                jump_ok = True
                j = p.get('jump') or {}
                if j.get('enabled'):
                    jump_ok = bool(profiles.has_jump_cred(p['id'], p)) and bool(profiles.get_jump_fingerprint(p['id'], p))
                auto_avail = bool(p.get('autoLogin') and has_cred and has_fp and jump_ok)
            return {
                'loggedIn': self.logged_in,
                'offline': self.offline,
                'profile': pub,
                'hostInfo': dict(self.host_info),
                'lastError': self.last_error,
                'autoLoginAvailable': auto_avail,
                'mock': self.is_mock(),
                'serverTime': time.time(),
            }

    # ---------------- 底层 PowerShell 调用 ----------------
    def _ps(self, action, profile, pwd='', jump_pwd='', use_saved=True):
        """调用 hf_web.ps1 的认证动作。pwd 为空时由 PS 使用该 profile 目录下的 DPAPI 凭据。"""
        import ps_bridge
        env = profiles.profile_env(profile, _b64(pwd) if pwd else '', _b64(jump_pwd) if jump_pwd else '')
        try:
            return {'ok': True, 'data': ps_bridge.run_ps(action, extra_env=env, use_session=False, timeout=60)}
        except ps_bridge.PsError as e:
            return {'ok': False, 'error': str(e)}
        except Exception as e:
            return {'ok': False, 'error': str(e)}

    def _mock_probe(self, p, pwd):
        pid = p.get('id')
        if p.get('host') in ('0.0.0.0', 'offline', 'invalid'):
            return {'ok': False, 'error': '连接失败：无法连接 %s:%s（模拟主机不可达）' % (p.get('host'), p.get('port'))}
        if pwd == 'wrong' or pwd == 'bad':
            return {'ok': False, 'error': '认证失败：用户名或密码错误（模拟）'}
        if not pwd and not profiles.has_cred(pid, p):
            return {'ok': False, 'error': '请输入密码'}
        j = p.get('jump') or {}
        res = {'ok': True, 'fingerprint': _mock_fp('%s:%s' % (p.get('host'), p.get('port'))), 'jumpFingerprint': ''}
        if j.get('enabled'):
            jp = self._jump_pwd_for_mock(p, p.get('_probe_jump_pwd') or '')
            if not jp:
                return {'ok': False, 'error': '跳板机需要密码'}
            res['jumpFingerprint'] = _mock_fp('jump|%s:%s' % (j.get('host'), j.get('port')))
        return res

    def _mock_verify(self, p, pwd, jump_pwd):
        r = self._mock_probe(p, pwd)
        if not r.get('ok'):
            return r
        return {'ok': True, 'out': 'admin-mock\n%s\n%s' % (p.get('user'), time.strftime('%Y-%m-%d %H:%M:%S'))}

    def _jump_pwd_for_mock(self, p, given):
        if given:
            return given
        pid = p.get('id')
        if pid in self.session_jump_pwd and self.session_jump_pwd[pid]:
            return self.session_jump_pwd[pid]
        if profiles.has_jump_cred(pid, p):
            return '__saved__'
        return ''

    # ---------------- 连接流程 ----------------
    def connect(self, payload):
        """登录/连接/切换服务器。
        payload: {profile_id?, profile?, password?, jump_password?, rememberPassword, autoLogin,
                  trustFingerprint?, trustJumpFingerprint?}
        """
        payload = payload if isinstance(payload, dict) else {}
        with self._lock:
            self.last_error = ''
            profiles.ensure_initialized()
            mock = self.is_mock()
            pid = str(payload.get('profile_id') or '').strip()
            pin = payload.get('profile') if isinstance(payload.get('profile'), dict) else {}
            if not pid:
                pid = str(pin.get('id') or '').strip()
            existing = profiles.get_profile(pid) if pid else None
            if pid and not existing:
                return {'ok': False, 'code': 'not_found', 'error': '服务器配置不存在（可能已被删除），请重新选择或添加服务器'}
            password = str(payload.get('password') or '')
            if password == '':  # 空白：使用已保存的 DPAPI 密码（若存在）
                password = ''
            jump_password = str(payload.get('jump_password') or '')
            remember = bool(payload.get('rememberPassword'))
            auto = bool(payload.get('autoLogin'))
            trust_fp = str(payload.get('trustFingerprint') or '').strip().upper()
            trust_jfp = str(payload.get('trustJumpFingerprint') or '').strip().upper()
            is_new = existing is None
            try:
                merged = profiles.normalize(pin, existing=existing or {})
            except profiles.ProfileError as e:
                return {'ok': False, 'code': 'invalid', 'error': str(e)}
            if not merged.get('nodes'):
                return {'ok': False, 'code': 'invalid', 'error': '该服务器未配置计算节点列表，请先在「服务器管理」中添加节点'}
            if is_new:
                import secrets as _secrets
                pid = 'srv-' + _secrets.token_hex(4)
                merged['id'] = pid
                merged['createdAt'] = time.time()
            merged['rememberPassword'] = remember
            merged['autoLogin'] = auto
            temp_profile = dict(merged)
            temp_profile['id'] = pid

            # 密码检查：未输入时尝试使用已保存 DPAPI 凭据
            has_saved = profiles.has_cred(pid, existing) if existing else False
            if not password and not has_saved:
                return {'ok': False, 'code': 'password_required', 'error': '请输入密码'}
            if not remember and not password and has_saved:
                return {'ok': False, 'code': 'password_required',
                        'error': '未勾选「记住密码」时请输入密码（不会读取已保存密码）'}
            j = merged.get('jump') or {}
            jump_has_saved = profiles.has_jump_cred(pid, existing) if existing else False
            if j.get('enabled'):
                if not jump_password and not jump_has_saved and pid not in self.session_jump_pwd:
                    return {'ok': False, 'code': 'jump_password_required', 'error': '已启用 SSH 跳板机，请输入跳板机密码'}

            # 1) 探测主机指纹并认证（不信任任何主机密钥，只取指纹）
            temp_profile['_probe_jump_pwd'] = jump_password
            if mock:
                pr = self._mock_probe(temp_profile, password)
            else:
                import ps_bridge
                env = profiles.profile_env(temp_profile, _b64(password) if password else '', _b64(jump_password) if jump_password else '')
                # 未提供密码时使用已保存凭据：profile_env 指向 existing profile dir（若 new 无 cred 已被上面拦截）
                if is_new and not profile_dir_exists(pid) and not password:
                    pass
                try:
                    pr = {'ok': True, 'data': ps_bridge.run_ps('probe', extra_env=env, use_session=False, timeout=75)}
                except ps_bridge.PsError as e:
                    pr = {'ok': False, 'error': str(e)}
                except Exception as e:
                    pr = {'ok': False, 'error': str(e)}
                if pr.get('ok'):
                    d = pr.get('data') or {}
                    pr = {'ok': True, 'fingerprint': str(d.get('fingerprint') or '').strip().upper(),
                          'jumpFingerprint': str(d.get('jumpFingerprint') or '').strip().upper()}
            if not pr.get('ok'):
                err = pr.get('error') or '连接失败'
                if not mock:
                    err = classify_error(err, merged.get('host'), merged.get('port'))
                # 清理未保存的新 profile 临时目录
                if is_new:
                    _cleanup_temp(pid)
                return {'ok': False, 'code': 'connect_failed', 'error': err}

            actual_fp = pr.get('fingerprint') or ''
            actual_jfp = pr.get('jumpFingerprint') or ''
            if not profiles.FP_RE.match(actual_fp):
                if is_new:
                    _cleanup_temp(pid)
                return {'ok': False, 'code': 'probe_failed', 'error': '未能获取服务器主机指纹，已拒绝继续'}
            if j.get('enabled') and not profiles.FP_RE.match(actual_jfp):
                if is_new:
                    _cleanup_temp(pid)
                return {'ok': False, 'code': 'probe_failed', 'error': '未能获取跳板机主机指纹，已拒绝继续'}

            # 2) 主机指纹校验：已保存必须一致；首次必须人工确认
            saved_fp = profiles.get_fingerprint(pid, existing) if existing else (profiles.get_fingerprint(pid) if not is_new else '')
            if saved_fp and saved_fp.upper() != actual_fp:
                if is_new:
                    _cleanup_temp(pid)
                msg = '主机指纹不匹配！已保存指纹 %s，本次连接指纹 %s —— 已拒绝登录。若确认服务器已更换主机密钥，请在「服务器管理」中手动清除该服务器指纹后重试。' % (saved_fp, actual_fp)
                self.last_error = msg
                return {'ok': False, 'code': 'fingerprint_mismatch', 'error': msg,
                        'savedFingerprint': saved_fp, 'fingerprint': actual_fp}
            saved_jfp = profiles.get_jump_fingerprint(pid, existing) if existing else ''
            if j.get('enabled') and saved_jfp and saved_jfp.upper() != actual_jfp:
                if is_new:
                    _cleanup_temp(pid)
                msg = '跳板机主机指纹不匹配！已保存指纹 %s，本次连接指纹 %s —— 已拒绝登录。' % (saved_jfp, actual_jfp)
                self.last_error = msg
                return {'ok': False, 'code': 'jump_fingerprint_mismatch', 'error': msg,
                        'savedFingerprint': saved_jfp, 'fingerprint': actual_jfp}

            need_trust = (not saved_fp)
            jump_trust_ok = (not j.get('enabled')) or bool(saved_jfp) or bool(trust_jfp and trust_jfp == actual_jfp)
            if need_trust:
                if trust_fp and trust_fp == actual_fp and jump_trust_ok:
                    profiles.write_fingerprints(pid, actual_fp, actual_jfp if j.get('enabled') else '')
                    # 临时目录中的 runtime_config 可能已写；用于后续 verify
                    profiles.write_runtime_config(temp_profile)
                elif trust_fp and trust_fp != actual_fp:
                    if is_new:
                        _cleanup_temp(pid)
                    return {'ok': False, 'code': 'fingerprint_mismatch',
                            'error': '确认的主机指纹与本次探测不一致，已拒绝连接（指纹可能在确认期间发生变化）',
                            'fingerprint': actual_fp}
                else:
                    # 需要人工确认：保留临时 runtime 配置（不保存 server 配置与凭据），交由前端确认后重发
                    return {'ok': False, 'code': 'needs_fingerprint_confirm',
                            'fingerprint': actual_fp, 'jumpFingerprint': actual_jfp if j.get('enabled') else '',
                            'host': merged.get('host'), 'port': merged.get('port'), 'user': merged.get('user'),
                            'message': '首次连接，请核对主机指纹'}
            elif j.get('enabled') and not saved_jfp:
                if trust_jfp and trust_jfp == actual_jfp:
                    profiles.write_fingerprints(pid, actual_fp, actual_jfp)
                elif trust_jfp and trust_jfp != actual_jfp:
                    if is_new:
                        _cleanup_temp(pid)
                    return {'ok': False, 'code': 'jump_fingerprint_mismatch',
                            'error': '确认的跳板机指纹与本次探测不一致，已拒绝连接', 'jumpFingerprint': actual_jfp}
                else:
                    return {'ok': False, 'code': 'needs_fingerprint_confirm',
                            'fingerprint': actual_fp, 'jumpFingerprint': actual_jfp,
                            'host': merged.get('host'), 'port': merged.get('port'), 'user': merged.get('user'),
                            'message': '首次连接，请核对主机指纹（目标服务器与跳板机）'}
            elif j.get('enabled') and saved_fp and not saved_jfp:
                # 已有目标指纹但首次新增跳板机指纹：同样要求人工确认
                if trust_jfp and trust_jfp == actual_jfp:
                    profiles.write_fingerprints(pid, actual_fp, actual_jfp)
                else:
                    return {'ok': False, 'code': 'needs_fingerprint_confirm',
                            'fingerprint': actual_fp, 'jumpFingerprint': actual_jfp,
                            'host': merged.get('host'), 'port': merged.get('port'), 'user': merged.get('user'),
                            'message': '首次连接跳板机，请核对跳板机主机指纹'}

            # 3) 用已信任指纹验证连接（hostname / whoami / date）
            verify_ok = False
            verify_out = ''
            verify_err = ''
            if mock:
                vr = self._mock_verify(temp_profile, password, jump_password)
            else:
                import ps_bridge
                env = profiles.profile_env(temp_profile, _b64(password) if password else '', _b64(jump_password) if jump_password else '')
                if not password and jump_password:
                    # 密码使用已保存凭据，仅显式提供跳板机密码
                    env = profiles.profile_env(temp_profile, '', _b64(jump_password))
                try:
                    d = ps_bridge.run_ps('verify', extra_env=env, use_session=False, timeout=75)
                    vr = {'ok': True, 'out': str(d.get('out') or '')}
                except ps_bridge.PsError as e:
                    vr = {'ok': False, 'error': str(e)}
                except Exception as e:
                    vr = {'ok': False, 'error': str(e)}
            if vr.get('ok'):
                verify_ok = True
                verify_out = vr.get('out') or ''
            else:
                verify_err = vr.get('error') or '连接验证失败'
            if not verify_ok:
                err = verify_err if mock else classify_error(verify_err, merged.get('host'), merged.get('port'))
                if '指纹' not in err and ('fingerprint' in verify_err.lower() or 'hostkey' in verify_err.lower()):
                    err = '主机指纹校验失败，已拒绝连接：' + _clean_err(verify_err)[:200]
                # 若是“首次信任”写入后验证失败：保留指纹（已人工确认）但清理新 profile 临时目录/未保存配置
                if is_new:
                    _cleanup_temp(pid)
                self.last_error = err
                # 清理本次临时写入的指纹？指纹已人工确认，保留以便重试；无凭据保存
                return {'ok': False, 'code': 'verify_failed', 'error': err}

            # 4) 验证成功：保存/更新服务器配置、凭据（DPAPI）、会话
            host_info = _parse_who(verify_out)
            if mock:
                host_info = {'hostname': 'admin-mock', 'whoami': merged.get('user'), 'date': time.strftime('%Y-%m-%d %H:%M:%S'), 'raw': verify_out}
            # 凭据处理（先保存凭据，确保失败时可回滚；新 profile 在保存凭据前需存在配置）
            try:
                store = profiles._load_store()
                merged['id'] = pid
                merged['rememberPassword'] = remember
                merged['autoLogin'] = auto
                merged['updatedAt'] = time.time()
                if is_new:
                    merged['createdAt'] = time.time()
                    store['servers'].append(merged)
                else:
                    for i, x in enumerate(store.get('servers', [])):
                        if x.get('id') == pid:
                            store['servers'][i] = merged
                            break
                store['activeId'] = pid
                profiles._save_store(store)
                profiles.write_runtime_config(merged)
                profiles.write_active_config(merged)
            except Exception as e:
                if is_new:
                    _cleanup_temp(pid)
                return {'ok': False, 'code': 'save_failed', 'error': '保存服务器配置失败：%s' % e}

            try:
                if remember:
                    if password or jump_password:
                        profiles.save_credentials(pid, password if password else '', jump_password if jump_password else '')
                    # 未提供密码但已有已保存凭据：保留原凭据，标记 rememberPassword=True
                    cur = profiles.get_profile(pid)
                    if password or jump_password:
                        cur = profiles.update_profile_fields(pid, {'rememberPassword': True, 'autoLogin': auto})
                else:
                    profiles.clear_credentials(pid)
                    profiles.update_profile_fields(pid, {'rememberPassword': False, 'autoLogin': auto})
                cur = profiles.get_profile(pid)
                if cur:
                    profiles.write_active_config(cur)
            except Exception as e:
                return {'ok': False, 'code': 'cred_save_failed', 'error': '保存加密凭据失败：%s' % e}

            # 会话状态
            self.session_pwd = {}
            self.session_jump_pwd = {}
            if not remember and password:
                self.session_pwd[pid] = password
            if (merged.get('jump') or {}).get('enabled') and not remember and jump_password:
                self.session_jump_pwd[pid] = jump_password
            self.logged_in = True
            self.offline = False
            self.profile_id = pid
            self.host_info = host_info
            self.last_error = ''
            return {
                'ok': True, 'code': 'connected', 'message': '连接成功',
                'state': self.state(),
                'profile': profiles.public_profile(profiles.get_profile(pid)),
                'hostInfo': host_info,
            }

    # ---------------- 自动登录 ----------------
    def auto_login(self):
        with self._lock:
            profiles.ensure_initialized()
            p = self._active()
            if not p:
                return {'ok': False, 'code': 'no_profile', 'error': '没有可用的服务器配置'}
            if not p.get('autoLogin'):
                return {'ok': False, 'code': 'auto_login_disabled', 'error': '当前服务器未开启自动登录'}
            pid = p['id']
            has_cred = profiles.has_cred(pid, p) if self.is_mock() else profiles.has_cred(pid, p)
            if not has_cred:
                return {'ok': False, 'code': 'no_credential', 'error': '未保存密码（DPAPI 凭据不存在），请重新输入密码'}
            if not profiles.get_fingerprint(pid, p):
                return {'ok': False, 'code': 'no_fingerprint', 'error': '未信任主机指纹，请重新连接并人工确认指纹'}
            j = p.get('jump') or {}
            if j.get('enabled') and not profiles.has_jump_cred(pid, p):
                return {'ok': False, 'code': 'no_jump_credential', 'error': '跳板机密码未保存，无法自动登录'}
            # 用已保存 DPAPI 凭据验证连接（不向浏览器/前端返回密码）
            if self.is_mock():
                vr = {'ok': True, 'out': 'admin-mock\n%s\n%s' % (p.get('user'), time.strftime('%Y-%m-%d %H:%M:%S'))}
            else:
                import ps_bridge
                env = profiles.profile_env(p)
                try:
                    d = ps_bridge.run_ps('verify', extra_env=env, use_session=False, timeout=75)
                    vr = {'ok': True, 'out': str(d.get('out') or '')}
                except ps_bridge.PsError as e:
                    vr = {'ok': False, 'error': str(e)}
                except Exception as e:
                    vr = {'ok': False, 'error': str(e)}
            if not vr.get('ok'):
                err = vr.get('error') or '自动登录失败'
                if not self.is_mock():
                    err = classify_error(err, p.get('host'), p.get('port'))
                self.logged_in = False
                self.offline = False
                self.last_error = ('自动登录失败：' + err)
                return {'ok': False, 'code': 'auto_login_failed', 'error': self.last_error,
                        'fingerprint': profiles.get_fingerprint(pid, p)}
            host_info = _parse_who(vr.get('out') or '')
            self.session_pwd = {}
            self.session_jump_pwd = {}
            self.logged_in = True
            self.offline = False
            self.profile_id = pid
            self.host_info = host_info
            self.last_error = ''
            return {'ok': True, 'code': 'connected', 'message': '自动登录成功', 'state': self.state(),
                    'profile': profiles.public_profile(p), 'hostInfo': host_info}

    # ---------------- 离线 / 注销 / 清除 ----------------
    def enter_offline(self):
        with self._lock:
            profiles.ensure_initialized()
            self.logged_in = False
            self.offline = True
            self.host_info = {}
            self.last_error = ''
            return {'ok': True, 'state': self.state()}

    def logout(self, clear_credential=False):
        with self._lock:
            p = self._active()
            pid = p['id'] if p else ''
            if clear_credential and pid:
                try:
                    profiles.clear_credentials(pid)
                    self._set_profile_patch(pid, {'rememberPassword': False, 'autoLogin': False})
                except Exception as e:
                    self.last_error = '清除凭据失败：%s' % e
            elif pid:
                # 主动注销：关闭自动登录，避免下次启动自动进入
                try:
                    self._set_profile_patch(pid, {'autoLogin': False})
                except Exception:
                    pass
            self.logged_in = False
            self.offline = False
            self.session_pwd = {}
            self.session_jump_pwd = {}
            self.host_info = {}
            return {'ok': True, 'state': self.state(), 'message': '已退出登录'}

    def clear_credential(self, profile_id=None):
        with self._lock:
            pid = str(profile_id or (self._active() or {}).get('id') or '')
            if not pid or not profiles.get_profile(pid):
                return {'ok': False, 'error': '服务器配置不存在'}
            try:
                profiles.clear_credentials(pid)
            except Exception as e:
                return {'ok': False, 'error': '清除凭据失败：%s' % e}
            self.session_pwd.pop(pid, None)
            self.session_jump_pwd.pop(pid, None)
            act = self._active()
            if self.logged_in and act and act['id'] == pid and not profiles.has_cred(pid):
                # 当前登录会话使用过已清除的凭据：退出当前登录
                self.logged_in = False
                self.offline = False
                self.host_info = {}
            return {'ok': True, 'message': '已清除该服务器的保存凭据', 'state': self.state()}

    def clear_fingerprint(self, profile_id=None):
        with self._lock:
            pid = str(profile_id or (self._active() or {}).get('id') or '')
            if not pid or not profiles.get_profile(pid):
                return {'ok': False, 'error': '服务器配置不存在'}
            was_active_session = self.logged_in and (self.profile_id == pid or (self._active() or {}).get('id') == pid)
            try:
                profiles.clear_fingerprints(pid)
            except Exception as e:
                return {'ok': False, 'error': '清除主机指纹失败：%s' % e}
            if was_active_session:
                self.logged_in = False
                self.offline = False
                self.host_info = {}
                self.session_pwd = {}
                self.session_jump_pwd = {}
            return {'ok': True, 'message': '已清除该服务器的主机指纹（下次连接需重新人工确认）', 'state': self.state()}


def profile_dir_exists(pid):
    try:
        return profiles.profile_dir(pid).exists()
    except Exception:
        return False


def _cleanup_temp(pid):
    try:
        d = profiles.profile_dir(pid)
        p = profiles.get_profile(pid)
        if p is None and d.exists():
            # 仅当不是正式保存的 profile 时才清理
            store = profiles._load_store()
            if not any(x.get('id') == pid for x in store.get('servers', [])):
                import shutil
                shutil.rmtree(str(d), ignore_errors=True)
    except Exception:
        pass


_AUTH = None
_AUTH_LOCK = threading.Lock()


def get_auth():
    global _AUTH
    with _AUTH_LOCK:
        if _AUTH is None:
            _AUTH = AuthManager()
            try:
                profiles.ensure_initialized()
            except Exception:
                pass
        return _AUTH
