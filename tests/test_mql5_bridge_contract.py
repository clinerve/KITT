import re
from pathlib import Path


SOURCE = (
    Path(__file__).resolve().parents[1]
    / "bridge_agent"
    / "mql5"
    / "KITT_Telemetry_Bridge.mq5"
)


def _strip_comments_and_strings(source: str) -> str:
    output = []
    index = 0
    state = "code"
    while index < len(source):
        char = source[index]
        following = source[index + 1] if index + 1 < len(source) else ""
        if state == "code":
            if char == "/" and following == "/":
                state = "line_comment"
                output.extend("  ")
                index += 2
                continue
            if char == "/" and following == "*":
                state = "block_comment"
                output.extend("  ")
                index += 2
                continue
            if char == '"':
                state = "string"
                output.append(" ")
                index += 1
                continue
            if char == "'":
                state = "character"
                output.append(" ")
                index += 1
                continue
            output.append(char)
            index += 1
            continue
        if state == "line_comment":
            if char == "\n":
                state = "code"
                output.append("\n")
            else:
                output.append(" ")
            index += 1
            continue
        if state == "block_comment":
            if char == "*" and following == "/":
                state = "code"
                output.extend("  ")
                index += 2
            else:
                output.append("\n" if char == "\n" else " ")
                index += 1
            continue
        if state == "string":
            if char == "\\":
                output.extend("  ")
                index += 2
            elif char == '"':
                state = "code"
                output.append(" ")
                index += 1
            else:
                output.append("\n" if char == "\n" else " ")
                index += 1
        if state == "character":
            if char == "\\":
                output.extend("  ")
                index += 2
            elif char == "'":
                state = "code"
                output.append(" ")
                index += 1
            else:
                output.append("\n" if char == "\n" else " ")
                index += 1
    return "".join(output)


def test_mql5_bridge_is_read_only():
    source = SOURCE.read_text(encoding="utf-8")
    forbidden = re.compile(
        r"\b(?:OrderSend|OrderSendAsync|OrderModify|OrderDelete|"
        r"PositionClose|PositionModify|PositionOpen)\s*\("
    )
    assert forbidden.search(source) is None
    assert "void OnTick()" in source
    assert "void OnTimer()" in source
    assert "WebRequest(" in source


def test_mql5_bridge_matches_authenticated_heartbeat_contract():
    source = SOURCE.read_text(encoding="utf-8")
    required = (
        "CryptEncode(CRYPT_HASH_SHA256",
        "X-KITT-Timestamp:",
        "X-KITT-Nonce:",
        "X-KITT-Signature:",
        "/bridge/heartbeat",
        "candle_batches",
        "instruments",
        "account_currency",
        "account_trade_mode",
        "terminal_id",
        "KITT_TerminalInstanceId()",
        "ACCOUNT_TRADE_MODE_DEMO",
        "ACCOUNT_TRADE_MODE_REAL",
        "ACCOUNT_TRADE_MODE_CONTEST",
        "trade_tick_value",
        "SymbolInfoSessionTrade(",
        "GetBrokerTradeSessionState(",
        "trade_session_known",
        "trade_session_open",
        "SYMBOL_TRADE_TICK_VALUE_LOSS",
        "SYMBOL_TRADE_TICK_VALUE_PROFIT",
        "SYMBOL_TRADE_CONTRACT_SIZE",
        "SYMBOL_CURRENCY_PROFIT",
        "SYMBOL_CURRENCY_MARGIN",
        "OrderCalcMargin(",
        "margin_per_lot_buy",
        "margin_per_lot_sell",
        "ACCOUNT_LEVERAGE",
        "ACCOUNT_MARGIN",
        "ACCOUNT_MARGIN_FREE",
        "used_margin",
        "free_margin",
        "positions",
        "deals",
        "DEAL_ENTRY",
        "DEAL_COMMISSION",
        "DEAL_SWAP",
        "DEAL_FEE",
        "deal_history_truncated",
        "POSITION_IDENTIFIER",
        "POSITION_MAGIC",
        "POSITION_TIME_MSC",
        "PERIOD_M1",
        "PERIOD_W1",
        "TimeTradeServer()",
        "TimeGMT()",
        "RefreshServerUtcOffset()",
        "g_server_utc_offset_seconds",
        "bridge/signals/poll",
        "SendSignalPoll()",
        "SignalPollSeconds",
    )
    for token in required:
        assert token in source


def test_mql5_bridge_source_has_balanced_delimiters():
    source = _strip_comments_and_strings(SOURCE.read_text(encoding="utf-8"))
    stack = []
    pairs = {")": "(", "]": "[", "}": "{"}
    for char in source:
        if char in "([{":
            stack.append(char)
        elif char in ")]}":
            assert stack, f"Unexpected closing delimiter: {char}"
            assert stack.pop() == pairs[char]
    assert not stack



def test_mql5_compile_helper_requires_zero_errors_and_ignores_binary_artifacts():
    script = (SOURCE.parent / "compile.ps1").read_text(encoding="utf-8")
    assert "/compile:" in script
    assert "/log:" in script
    assert "Result:\\s*0 errors" in script
    assert "Do not attach this EA" in script
    assert "Remove-Item -LiteralPath $compiledPath -Force" in script
    assert "$MetaEditorPath = [string](@($candidates)[0])" in script
    assert "MetaEditor may return a non-zero process code" in script
    assert "if ($process.ExitCode -ne 0)" in script
    assert script.index("if ($log -notmatch") < script.index("if ($process.ExitCode -ne 0)")
    assert script.index("if (-not (Test-Path -LiteralPath $compiledPath -PathType Leaf))") < script.index("if ($process.ExitCode -ne 0)")
    ignore = (SOURCE.parents[2] / ".gitignore").read_text(encoding="utf-8")
    assert "*.ex5" in ignore


def test_mql5_bridge_uses_dynamic_server_utc_offset_and_builds_one_payload():
    source = SOURCE.read_text(encoding="utf-8")
    assert "ServerUtcOffsetHours" not in source
    assert "TimeTradeServer()" in source
    assert "TimeGMT()" in source
    assert "RefreshServerUtcOffset()" in source
    assert "BuildHeartbeatPayload(include_candles)" in source
    assert "BuildHeartbeatPayload(false)" not in source
    assert "BuildHeartbeatPayload(true)" not in source


def test_mql5_signal_poll_is_authenticated_and_read_only():
    source = SOURCE.read_text(encoding="utf-8")
    poll = source[source.index("bool SendSignalPoll()"):source.index("bool IsSafeApiBaseUrl")]
    assert r'string payload = "{\"limit\":1}";' in poll
    assert 'HmacSha256("", canonical, signature)' in poll
    assert 'AgentBaseUrl+"/sign"' in source
    assert "input string SharedSecret" not in source
    assert "input string BrokerCode" not in source
    assert "input string ExpectedAccountLogin" not in source
    assert "input string ExpectedServerName" not in source
    assert 'WebRequest("POST"' in poll
    assert 'Comment("KITT approved signal received (no trade submitted)' in source
    assert "OrderSend(" not in poll
    assert "PositionClose(" not in poll


def test_mql5_signal_parser_validates_account_risk_and_acknowledges_without_trading():
    source = SOURCE.read_text(encoding="utf-8")
    assert "bool JsonReadString(" in source
    assert "bool JsonReadNumber(" in source
    assert "bool JsonReadBoolean(" in source
    assert "bool ExtractFirstSignal(" in source
    assert "bool ValidateAndAcknowledgeSignal(" in source
    assert "broker != BrokerCode || account_id != ExpectedAccountLogin" in source
    assert "else if(!risk_approved)" in source
    assert 'SendSignalAcknowledgement(signal_id, "RECEIVED", "")' in source
    assert 'StringFind(acknowledgement, "\\"status\\":\\"accepted\\"")' in source
    assert 'SendSignalAcknowledgement(signal_id, "REJECTED", rejection)' in source
    assert 'SendSignalAcknowledgement(signal_id, "REJECTED", "Signal is missing required or correctly typed fields.")' in source
    assert "OrderSend(" not in source
    assert "PositionClose(" not in source


def test_execution_module_separately_gates_demo_and_live_account_modes():
    source = (SOURCE.parent / "KITT_DemoExecution.mqh").read_text(encoding="utf-8")
    assert "EnableDemoOrderExecution" in source
    assert "EnableLiveOrderExecution" in source
    assert "EnableLiveLongExecution" in source
    assert "input bool EnableDemoOrderExecution = false;" in SOURCE.read_text(encoding="utf-8")
    assert "input bool EnableLiveOrderExecution = false;" in SOURCE.read_text(encoding="utf-8")
    assert "input bool EnableLiveLongExecution = false;" in SOURCE.read_text(encoding="utf-8")
    assert "ACCOUNT_TRADE_MODE_DEMO" in source
    assert "ACCOUNT_TRADE_MODE_REAL" in source
    assert "bool live_ok = (EnableLiveOrderExecution || EnableLiveLongExecution)" in source
    assert "mode == ACCOUNT_TRADE_MODE_REAL" in source
    assert "KITT_ExecutionAllowed()" in source
    assert "bool KITT_PositionManagementAllowed()" in source
    assert "if(!KITT_ExecutionAllowed()&&!KITT_PositionManagementAllowed()) return true;" in source
    assert "KITT_PositionManagementAllowed()" in source
    assert 'StringFind(server, "demo")' in source
    assert 'StringFind(server, "trial")' in source
    assert "ExpectedAccountLogin" in source
    assert "ExpectedServerName" in source
    assert "OrderCheck(request,check)" in source
    assert "OrderSend(request,result)" in source
    assert "GlobalVariableSet(marker" in source
    assert "GlobalVariablesFlush()" in source
    assert "ACCOUNT_MARGIN_MODE_RETAIL_NETTING" in source
    assert "ACCOUNT_MARGIN_MODE_EXCHANGE" in source
    assert "KITT_TerminalInstanceId()" in source
    assert "TERMINAL_DATA_PATH" in source
    assert "terminal_id" in source
    assert "risk_cash" in source
    assert "TimeTradeServer()" in source
    assert "quote_age_seconds > 15" in source
    assert "SYMBOL_TRADE_TICK_VALUE_LOSS" in source
    assert "KITT_ManageDemoPosition" in source
    assert "TRADE_ACTION_SLTP" in source
    assert "PositionGetInteger(POSITION_MAGIC)!=(long)position_magic" in source
    assert "TRADE_ACTION_DEAL" in source
    assert "KITT-MGMT:" in source
    assert 'JsonReadString(json,"position_comment",position_comment)' in source
    assert 'JsonReadNumber(json,"position_magic",position_magic)' in source
    assert 'request.magic=(ulong)position_magic' in source
    assert 'StringLen(position_comment)>31' in source
    assert 'position_magic>2147483647.0' in source
    assert 'owner_tag+":"+StringSubstr(id,0,12)' in source
    assert 'StringFind(owner_tag,"KQ")==0||StringFind(owner_tag,"KL")==0' in source
    assert 'StringFind(position_comment,"KQ")==0 || StringFind(position_comment,"KL")==0' in source
    assert "Position-management command expired." in source
    assert "expires-=(TimeLocal()-TimeGMT())" in source
    assert "expires -= (TimeLocal()-TimeGMT())" in source
    assert 'KITT_SendExecutionAck(id,"UNKNOWN"' in source
    assert "PositionClose(" not in source
    assert "PositionModify(" not in source
    assert '#include "KITT_DemoExecution.mqh"' in SOURCE.read_text(encoding="utf-8")


def test_demo_execution_module_source_has_balanced_delimiters():
    source = (SOURCE.parent / "KITT_DemoExecution.mqh").read_text(encoding="utf-8")
    stripped = _strip_comments_and_strings(source)
    stack = []
    pairs = {")": "(", "]": "[", "}": "{"}
    for char in stripped:
        if char in "([{":
            stack.append(char)
        elif char in ")]}":
            assert stack, f"Unexpected closing delimiter: {char}"
            assert stack.pop() == pairs[char]
    assert not stack


def test_execution_poll_is_separate_from_signal_and_heartbeat_polling():
    source = SOURCE.read_text(encoding="utf-8")
    module = (SOURCE.parent / "KITT_DemoExecution.mqh").read_text(encoding="utf-8")
    assert "KITT_PollDemoExecution();" in source
    assert "/bridge/execution/poll" in module
    assert "ExecutionPollSeconds" in module
    assert "SignalPollSeconds" not in module


def test_mql5_bridge_unknown_account_mode_fails_closed():
    source = SOURCE.read_text(encoding="utf-8")
    assert 'trade_mode==ACCOUNT_TRADE_MODE_CONTEST ? "CONTEST" : "UNKNOWN"' in source
    assert 'trade_mode==ACCOUNT_TRADE_MODE_CONTEST ? "CONTEST" : "CONTEST"' not in source

def test_mql5_json_escape_handles_backslashes_and_quotes():
    source = SOURCE.read_text(encoding="utf-8")
    assert 'StringReplace(escaped, "\\\\", "\\\\\\\\");' in source
    assert 'StringReplace(escaped, "\\\"", "\\\\\\\"");' in source

def test_mql5_execution_validates_symbol_divisors_before_normalization():
    module = (SOURCE.parent / "KITT_DemoExecution.mqh").read_text(encoding="utf-8")
    start = module.index("bool KITT_ExecuteDemoCommand")
    execute = module[start:]
    validation = execute.index("!IsFinitePositive(tick_size)")
    volume_normalization = execute.index("actual_volume=NormalizeDouble")
    price_normalization = execute.index("MathRound(sl/tick_size)")
    assert validation < volume_normalization < price_normalization
    assert "!IsFinitePositive(step)" in execute
    assert "!IsFinitePositive(min_volume)" in execute
    assert "!IsFinitePositive(max_volume)" in execute
    assert "min_volume>max_volume" in execute
    assert "step>max_volume" in execute
    assert "digits<0||digits>10" in execute



def test_mql5_position_close_validates_volume_step_before_normalization():
    module = (SOURCE.parent / "KITT_DemoExecution.mqh").read_text(encoding="utf-8")
    close = module.index('else if(action=="CLOSE")')
    validation = module.index("!IsFinitePositive(step)", close)
    normalization = module.index("MathFloor((volume+1e-10)/step)", close)
    assert validation < normalization
    assert "!IsFinitePositive(minimum)" in module[close:normalization]
    assert "!IsFinitePositive(maximum)" in module[close:normalization]
    assert "minimum>maximum" in module[close:normalization]
    assert "step>maximum" in module[close:normalization]


def test_mql5_position_management_validates_identity_and_quote_before_mutation():
    module = (SOURCE.parent / "KITT_DemoExecution.mqh").read_text(encoding="utf-8")
    start = module.index("bool KITT_ManageDemoPosition")
    end = module.index("bool KITT_ExecuteDemoCommand", start)
    manage = module[start:end]
    assert "IntegerToString((long)requested_ticket)!=ticket_text" in manage
    assert "IntegerToString(position_identifier)!=position_identifier_text" in manage
    assert "PositionGetInteger(POSITION_IDENTIFIER)==position_identifier" in manage
    assert "!IsFinitePositive(position_magic)" in manage
    assert "position_magic>2147483647.0" in manage
    assert "MathFloor(position_magic)!=position_magic" in manage
    assert "!IsFinitePositive(tick.bid)||!IsFinitePositive(tick.ask)" in manage
    assert "(long)TimeTradeServer()-(long)tick.time < -5" in manage
    assert "!IsFinitePositive(point)||!IsFinitePositive(tick_size)" in manage
    assert "MathRound(sl/tick_size)*tick_size" in manage


def test_mql5_default_deal_history_lookback_passes_startup_validation():
    source = SOURCE.read_text(encoding="utf-8")
    assert "input int DealHistoryLookbackHours = 2160;" in source
    assert "DealHistoryLookbackHours < 1 || DealHistoryLookbackHours > 2160" in source

def test_mql5_position_snapshot_marks_unreadable_positions_incomplete():
    source = SOURCE.read_text(encoding="utf-8")
    start = source.index("string BuildPositionSnapshot(")
    end = source.index("string BuildHeartbeatPayload(", start)
    snapshot = source[start:end]
    failed_selection = snapshot.index("if(ticket == 0 || !PositionSelectByTicket(ticket))")
    failed_selection_flag = snapshot.index("truncated = true;", failed_selection)
    invalid_position = snapshot.index("if(!IsFinitePositive(volume)", failed_selection)
    invalid_position_flag = snapshot.index("truncated = true;", invalid_position)
    assert failed_selection_flag < snapshot.index("continue;", failed_selection_flag)
    assert invalid_position_flag < snapshot.index("continue;", invalid_position_flag)
    assert "!MathIsValidNumber(stop_loss)" in snapshot
    assert "!MathIsValidNumber(take_profit)" in snapshot
    assert "|| !digits_valid || digits < 0 || digits > 10" in snapshot
    assert "a partial" in snapshot



def test_mql5_deal_history_cursor_isolated_by_server_identity():
    source = SOURCE.read_text(encoding="utf-8")
    start = source.index("string DealHistoryCursorPrefix()")
    end = source.index("\nvoid LoadDealHistoryCursor", start)
    function = source[start:end]
    assert "DealHistoryServerKey()" in function
    assert "server_key" in function
    server_key_start = source.index("string DealHistoryServerKey()")
    server_key_end = source.index("\nstring DealHistoryCursorPrefix", server_key_start)
    server_key_function = source[server_key_start:server_key_end]
    assert "AccountInfoString(ACCOUNT_SERVER)" in server_key_function
    assert 'string prefix = "KITT_DH_" + BrokerCode + "_" + IntegerToString(login) + "_";' in function
    assert "int max_server_length = 60 - StringLen(prefix);" in function
    assert "server_key = StringSubstr(server_key, 0, max_server_length);" in function
    assert "return prefix + server_key;" in function



def test_mql5_deal_history_cursor_uses_collision_resistant_server_identity():
    source = SOURCE.read_text(encoding="utf-8")
    assert "string DealHistoryServerKey()" in source
    assert "CryptEncode(CRYPT_HASH_SHA256, server_bytes, empty_key, digest)" in source
    assert 'StringSubstr(HexEncode(digest), 0, 16)' in source
    assert 'if(login <= 0 || server_key == "")' in source
    assert 'if(prefix == "")' in source


def test_mql5_deal_history_read_failures_hold_cursor_before_advancing():
    source = SOURCE.read_text(encoding="utf-8")
    start = source.index("string BuildDealHistorySnapshot")
    end = source.index("\nstring CanonicalSymbolForBroker", start)
    history = source[start:end]
    assert history.count("truncated = true;") >= 4
    assert "if(ticket == 0)" in history
    assert "if(time_msc <= 0)" in history
    assert "supported-symbol trade deal with an unknown entry classification" in history
    assert "break;" in history


def test_mql5_audit_history_lane_has_independent_account_server_scoped_checkpoint():
    source = SOURCE.read_text(encoding="utf-8")
    assert "void LoadDealHistoryAuditCursor(" in source
    assert "void PersistDealHistoryAuditCursor()" in source
    assert 'string valid_key = prefix + "_AV";' in source
    assert 'string start_key = prefix + "_AS";' in source
    assert 'string time_key = prefix + "_AT";' in source
    assert 'string ticket_key = prefix + "_AD";' in source
    load = source[source.index("void LoadDealHistoryAuditCursor"):source.index("void PersistDealHistoryAuditCursor")]
    persist = source[source.index("void PersistDealHistoryAuditCursor"):source.index("string BuildAuditDealHistorySnapshot")]
    assert "DealHistoryCursorPrefix()" in load
    assert "DealHistoryCursorPrefix()" in persist
    assert "GlobalVariablesFlush()" in persist
    assert 'GlobalVariableSet(valid_key, 0.0)' in persist
    assert 'GlobalVariableSet(valid_key, 1.0)' in persist


def test_mql5_audit_lane_pages_bounded_windows_and_revisits_rolling_horizon():
    source = SOURCE.read_text(encoding="utf-8")
    start = source.index("string BuildAuditDealHistorySnapshot")
    end = source.index("string BuildDealHistorySnapshot", start)
    audit = source[start:end]
    assert "const long window_seconds = 24 * 60 * 60;" in audit
    assert "HistorySelect((datetime)window_start, (datetime)window_end)" in audit
    assert "if(deal_count >= 500)" in audit
    assert "g_pending_audit_page_time_msc = time_msc;" in audit
    assert "g_pending_audit_page_ticket = (long)ticket;" in audit
    assert "long next_start = window_end + 1;" in audit
    assert "next_start = horizon_start;" in audit
    assert "truncated = false;" in audit
    assert "time_msc < page_time_msc" in audit
    assert "time_msc == page_time_msc && (long)ticket <= page_ticket" in audit


def test_mql5_forward_lane_sorts_history_before_advancing_cursor():
    source = SOURCE.read_text(encoding="utf-8")
    start = source.index("string BuildDealHistorySnapshot")
    end = source.index("\nstring CanonicalSymbolForBroker", start)
    history = source[start:end]
    assert "SortKITTDealHistoryRefs(history_refs, 0, history_ref_count - 1)" in history
    assert "ulong ticket = history_refs[i].ticket;" in history
    assert "long time_msc = history_refs[i].time_msc;" in history
    assert "if(truncated)" in history
    assert "Do not process a partial index snapshot" in history


def test_mql5_audit_lane_sorts_history_by_time_and_ticket_before_paging():
    source = SOURCE.read_text(encoding="utf-8")
    start = source.index("string BuildAuditDealHistorySnapshot")
    end = source.index("string BuildDealHistorySnapshot", start)
    audit = source[start:end]
    assert "struct KITTDealHistoryRef" in source
    assert "void SortKITTDealHistoryRefs" in source
    assert "SortKITTDealHistoryRefs(history_refs, 0, history_ref_count - 1)" in audit
    assert "history_refs[history_ref_count].time_msc = time_msc;" in audit
    assert "history_refs[history_ref_count].ticket = ticket;" in audit
    assert "history_ref_count++;" in audit
    assert "ulong ticket = history_refs[i].ticket;" in audit
    assert "long time_msc = history_refs[i].time_msc;" in audit
    assert "HistoryDealGetTicket(i)" in audit
    assert "does not promise" in audit
    assert "chronological index order." in audit


def test_mql5_audit_lane_does_not_advance_past_unreadable_or_malformed_deals():
    source = SOURCE.read_text(encoding="utf-8")
    start = source.index("string BuildAuditDealHistorySnapshot")
    end = source.index("string BuildDealHistorySnapshot", start)
    audit = source[start:end]
    assert "if(ticket == 0)" in audit
    assert "if(time_msc <= 0)" in audit
    assert "if(entry == \"\" || !IsFinitePositive(volume)" in audit
    assert "page_incomplete = true;" in audit
    assert "if(!page_incomplete)" in audit
    assert "g_pending_audit_page_time_msc = time_msc;" in audit
    assert "g_pending_audit_window_start = next_start;" in audit


def test_mql5_audit_cursor_is_persisted_only_after_accepted_heartbeat():
    source = SOURCE.read_text(encoding="utf-8")
    start = source.index("bool SendHeartbeat()")
    end = source.index("bool JsonReadString", start)
    heartbeat = source[start:end]
    accepted = heartbeat.index("if(status < 200 || status >= 300)")
    audit_persist = heartbeat.index("PersistDealHistoryAuditCursor();")
    assert accepted < audit_persist
    assert "BuildAuditDealHistorySnapshot(deal_history_audit_truncated)" in source
    assert '"\\"audit_deals\\":" + audit_deals_json' in source
    assert '"\\"deal_history_audit_truncated\\":" + (deal_history_audit_truncated ? "true" : "false")' in source
    assert '"\\"deal_history_audit_lookback_hours\\":" + IntegerToString(MathMax(1, DealHistoryLookbackHours))' in source


def test_mql5_forward_deal_cursor_remains_separate_from_rotating_audit_cursor():
    source = SOURCE.read_text(encoding="utf-8")
    forward = source[source.index("void PersistDealHistoryCursor"):source.index("void LoadDealHistoryAuditCursor")]
    audit = source[source.index("void PersistDealHistoryAuditCursor"):source.index("string BuildAuditDealHistorySnapshot")]
    assert 'string valid_key = prefix + "_V";' in forward
    assert 'string valid_key = prefix + "_AV";' in audit
    assert "PersistDealHistoryCursor();" in source
    assert "PersistDealHistoryAuditCursor();" in source


def test_mql5_heartbeat_clears_stale_pending_cursors_before_identity_checks():
    source = SOURCE.read_text(encoding="utf-8")
    start = source.index("string BuildHeartbeatPayload")
    end = source.index("bool RefreshServerUtcOffset", start)
    payload = source[start:end]
    assert payload.index("g_pending_deal_cursor_valid = false;") < payload.index("bool identity_matches")
    assert payload.index("g_pending_audit_cursor_valid = false;") < payload.index("bool identity_matches")



def test_mql5_order_submission_has_durable_write_ahead_and_broker_evidence_guards():
    module = (SOURCE.parent / "KITT_DemoExecution.mqh").read_text(encoding="utf-8")
    execute_start = module.index("bool KITT_ExecuteDemoCommand")
    execute = module[execute_start:]
    marker_guard = execute.index("if(GlobalVariableCheck(marker)||KITT_BrokerOrderAlreadySeen(comment_tag))")
    marker_write = execute.index("GlobalVariableSet(marker", marker_guard)
    marker_flush = execute.index("GlobalVariablesFlush()", marker_write)
    order_send = execute.index("bool sent=OrderSend(request,result)", marker_flush)
    uncertain_ack = execute.index('KITT_SendExecutionAck(id,"UNKNOWN"', order_send)
    assert marker_guard < marker_write < marker_flush < order_send < uncertain_ack

    seen_start = module.index("bool KITT_BrokerOrderAlreadySeen")
    seen_end = module.index("bool KITT_ManageDemoPosition", seen_start)
    seen = module[seen_start:seen_end]
    assert "PositionsTotal()" in seen
    assert "OrdersTotal()" in seen
    assert "HistoryOrdersTotal()" in seen
    assert "HistorySelect(to_time-90*86400,to_time)" in seen

    manage_start = module.index("bool KITT_ManageDemoPosition")
    manage_end = module.index("bool KITT_ExecuteDemoCommand", manage_start)
    manage = module[manage_start:manage_end]
    assert "PositionGetInteger(POSITION_IDENTIFIER)==position_identifier" in manage
    management_guard = manage.index("if(GlobalVariableCheck(marker))")
    management_write = manage.index("GlobalVariableSet(marker", management_guard)
    management_send = manage.index("bool sent=OrderSend(request,result)", management_write)
    assert management_guard < management_write < management_send



def test_mql5_write_ahead_marker_must_be_persisted_before_order_send():
    module = (SOURCE.parent / "KITT_DemoExecution.mqh").read_text(encoding="utf-8")
    execute = module[module.index("bool KITT_ExecuteDemoCommand"):]
    marker_set = execute.index("datetime marker_written=GlobalVariableSet(marker")
    marker_flush = execute.index("GlobalVariablesFlush()", marker_set)
    marker_check = execute.index("if(marker_written==0 || !GlobalVariableCheck(marker))", marker_flush)
    order_send = execute.index("bool sent=OrderSend(request,result)", marker_check)
    assert marker_set < marker_flush < marker_check < order_send
    assert "Write-ahead marker could not be persisted; no order was sent" in execute

    manage_start = module.index("bool KITT_ManageDemoPosition")
    manage_end = module.index("bool KITT_ExecuteDemoCommand", manage_start)
    manage = module[manage_start:manage_end]
    marker_set = manage.index("datetime marker_written=GlobalVariableSet(marker")
    marker_flush = manage.index("GlobalVariablesFlush()", marker_set)
    marker_check = manage.index("if(marker_written==0 || !GlobalVariableCheck(marker))", marker_flush)
    order_send = manage.index("bool sent=OrderSend(request,result)", marker_check)
    assert marker_set < marker_flush < marker_check < order_send
    assert "Position-management write-ahead marker could not be persisted" in manage


def test_mql5_duplicate_order_guard_checks_broker_deal_history():
    module = (SOURCE.parent / "KITT_DemoExecution.mqh").read_text(encoding="utf-8")
    start = module.index("bool KITT_BrokerOrderAlreadySeen")
    end = module.index("bool KITT_ManageDemoPosition", start)
    guard = module[start:end]
    assert "HistorySelect(to_time-90*86400,to_time)" in guard
    assert "HistoryOrdersTotal()" in guard
    assert "HistoryDealsTotal()" in guard
    assert "HistoryDealGetTicket(i)" in guard
    assert "HistoryDealGetString(ticket,DEAL_COMMENT)" in guard



def test_mql5_partial_position_close_stays_unknown_until_requested_volume_is_reconciled():
    module = (SOURCE.parent / "KITT_DemoExecution.mqh").read_text(encoding="utf-8")
    start = module.index("bool KITT_ManageDemoPosition")
    end = module.index("bool KITT_ExecuteDemoCommand", start)
    manage = module[start:end]
    partial = manage.index('if(action=="CLOSE" && result.retcode==TRADE_RETCODE_DONE_PARTIAL)')
    partial_ack = manage.index('KITT_SendExecutionAck(id,"UNKNOWN",ticket_text', partial)
    partial_return = manage.index("return false;", partial_ack)
    generic_done = manage.index("if(result.retcode==TRADE_RETCODE_DONE||result.retcode==TRADE_RETCODE_DONE_PARTIAL)", partial_return)
    assert partial < partial_ack < partial_return < generic_done
    assert "requested close volume is not yet proven complete" in manage
    assert "reconcile broker deals before retry" in manage


def test_mql5_nonfinal_order_send_results_are_never_reported_as_rejected_or_retried():
    module = (SOURCE.parent / "KITT_DemoExecution.mqh").read_text(encoding="utf-8")
    manage = module[module.index("bool KITT_ManageDemoPosition"):module.index("bool KITT_ExecuteDemoCommand")]
    execute = module[module.index("bool KITT_ExecuteDemoCommand"):module.index("bool KITT_PollDemoExecution")]
    assert 'KITT_SendExecutionAck(id,"UNKNOWN",ticket_text,result.price,result.volume,result.retcode' in manage
    assert 'KITT_SendExecutionAck(id,"UNKNOWN","",result.price,result.volume,result.retcode' in execute
    assert 'KITT_SendExecutionAck(id,"REJECTED",ticket_text,result.price' not in manage
    assert 'KITT_SendExecutionAck(id,"REJECTED","",result.price' not in execute


def test_mql5_definitive_symbol_and_tick_preflight_failures_release_command_reservation():
    module = (SOURCE.parent / "KITT_DemoExecution.mqh").read_text(encoding="utf-8")
    execute = module[module.index("bool KITT_ExecuteDemoCommand"):module.index("bool KITT_PollDemoExecution")]
    symbol_failure = execute.index('if(!SymbolSelect(broker_symbol,true))')
    symbol_rejection = execute.index('KITT_SendExecutionAck(id,"REJECTED","",0,0,0,"Broker symbol could not be selected; no order was submitted.")', symbol_failure)
    tick_failure = execute.index("if(!SymbolInfoTick(broker_symbol,tick))", symbol_rejection)
    tick_rejection = execute.index('KITT_SendExecutionAck(id,"REJECTED","",0,0,0,"Broker tick is unavailable; no order was submitted.")', tick_failure)
    marker_write = execute.index("GlobalVariableSet(marker")
    order_send = execute.index("bool sent=OrderSend(request,result)")
    assert symbol_failure < symbol_rejection < tick_failure < tick_rejection < marker_write < order_send



def test_mql5_stop_recovery_replaces_only_missing_or_wrong_side_stops():
    module = (SOURCE.parent / "KITT_DemoExecution.mqh").read_text(encoding="utf-8")
    start = module.index('if(action=="MODIFY")')
    end = module.index('else if(action=="CLOSE")', start)
    modify = module[start:end]
    assert '(old_sl>0&&old_sl<tick.bid&&new_sl<=old_sl)' in modify
    assert '(old_sl>tick.ask&&new_sl>=old_sl)' in modify
    assert 'new_sl>=tick.bid' in modify
    assert 'new_sl<=tick.ask' in modify
    assert 'tick.bid-new_sl<distance' in modify
    assert 'new_sl-tick.ask<distance' in modify
