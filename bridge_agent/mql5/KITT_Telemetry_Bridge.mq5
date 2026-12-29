//+------------------------------------------------------------------+
//| KITT_Telemetry_Bridge.mq5                                        |
//| MT5 -> KITT authenticated telemetry and account-mode execution     |
//| Backend strategy permissions and EA account checks gate entries.   |
//+------------------------------------------------------------------+
#property strict
#property version   "1.00"
#property description "KITT authenticated telemetry and account-mode execution with backend permissions."

input string ApiBaseUrl = "http://127.0.0.1:8000";
input string ProfileId = "default";
input string AgentBaseUrl = "http://127.0.0.1:8765";
string BrokerCode = "";
string ExpectedAccountLogin = "";
string ExpectedServerName = "";
input string EurUsdSymbol = "EURUSD";
input string XauUsdSymbol = "XAUUSD";
input int HeartbeatSeconds = 15;
input int CandleSyncSeconds = 60;
input int SignalPollSeconds = 1;
input bool EnableBrokerOrderExecution = false; // One account-agnostic switch for KITT Live Quick entries.
input bool EnableDemoOrderExecution = false; // Legacy telemetry compatibility; no longer selects a backend execution path.
input bool EnableLiveOrderExecution = false; // Legacy telemetry compatibility; no longer selects a backend execution path.
input bool EnableLiveLongExecution = false;
input bool EnableDemoPositionManagement = true;
input bool EnableLivePositionManagement = true;
input int ExecutionPollSeconds = 1;
input int MaxExecutionSlippagePoints = 20;
input long KittMagicNumber = 6121101;
input int CandleHistoryBars = 300;
input int CandleBackfillPageBars = 500;
input int CandleBackfillMaxBars = 20000;
input int DealHistoryLookbackHours = 2160; // 90-day bootstrap; subsequent recovery uses a durable account cursor.
input int HttpTimeoutMilliseconds = 10000;

long g_nonce_counter = 0;
long g_server_utc_offset_seconds = 0;
long g_pending_deal_cursor_time_msc = 0;
long g_pending_deal_cursor_ticket = 0;
bool g_pending_deal_cursor_valid = false;
long g_pending_audit_window_start = 0;
long g_pending_audit_page_time_msc = 0;
long g_pending_audit_page_ticket = 0;
bool g_pending_audit_cursor_valid = false;
datetime g_last_candle_sync = 0;
int g_candle_backfill_next_shift[2] = {0, 0};
int g_pending_candle_backfill_next_shift[2] = {0, 0};
bool g_pending_candle_backfill_valid[2] = {false, false};
datetime g_last_signal_poll = 0;
datetime g_last_execution_poll = 0;
datetime g_last_heartbeat_success = 0;
datetime g_last_heartbeat_attempt = 0;
datetime g_last_quote_tick_attempt = 0;
long g_last_quote_tick_msc = 0;
string g_api_url = "";
string g_endpoint_path = "";
string g_signal_poll_path = "";
string g_quote_tick_path = "";


// Convert UTF-8 text to bytes without the trailing NUL.
bool StringToUtf8Bytes(const string value, uchar &bytes[])
{
   int copied = StringToCharArray(value, bytes, 0, WHOLE_ARRAY, CP_UTF8);
   if(copied <= 0)
      return false;
   ArrayResize(bytes, copied - 1);
   return true;
}

string JsonEscape(const string value)
{
   string escaped = value;
   StringReplace(escaped, "\\", "\\\\");
   StringReplace(escaped, "\"", "\\\"");
   StringReplace(escaped, "\r", "\\r");
   StringReplace(escaped, "\n", "\\n");
   StringReplace(escaped, "\t", "\\t");
   return escaped;
}

string HexEncode(const uchar &bytes[])
{
   string output = "";
   for(int i = 0; i < ArraySize(bytes); i++)
      output += StringFormat("%02x", (int)bytes[i]);
   return output;
}

// HMAC-SHA256 compatible with Python's hmac.new(key, message, sha256).
bool HmacSha256(const string unused_secret, const string canonical, string &hex_digest)
{
   int p1=StringFind(canonical,"\n");
   int p2=(p1>=0 ? StringFind(canonical,"\n",p1+1) : -1);
   int p3=(p2>=0 ? StringFind(canonical,"\n",p2+1) : -1);
   int p4=(p3>=0 ? StringFind(canonical,"\n",p3+1) : -1);
   if(p1<=0 || p2<=p1 || p3<=p2 || p4<=p3) return false;
   string timestamp=StringSubstr(canonical,0,p1);
   string nonce=StringSubstr(canonical,p1+1,p2-p1-1);
   string method=StringSubstr(canonical,p2+1,p3-p2-1);
   string path=StringSubstr(canonical,p3+1,p4-p3-1);
   string payload=StringSubstr(canonical,p4+1);
   string request_json="{\"method\":\""+JsonEscape(method)+"\",\"path\":\""+JsonEscape(path)+"\",\"body\":\""+JsonEscape(payload)+"\",\"timestamp\":\""+timestamp+"\",\"nonce\":\""+nonce+"\"}";
   char request_body[]; int copied=StringToCharArray(request_json,request_body,0,WHOLE_ARRAY,CP_UTF8);
   if(copied<=0) return false; ArrayResize(request_body,copied-1);
   char response_body[]; string response_headers;
   int status=-1;
   int request_error=0;
   // A loopback socket can occasionally fail before the signer accepts the
   // request. Retrying the identical signing envelope is safe: the signer is
   // stateless and the backend nonce is consumed only after the API accepts it.
   for(int attempt=0; attempt<2; attempt++)
   {
      ResetLastError();
      status=WebRequest("POST",AgentBaseUrl+"/sign","Content-Type: application/json\r\n",HttpTimeoutMilliseconds,request_body,response_body,response_headers);
      request_error=GetLastError();
      if(status==200 || (status!=-1 && status!=1001))
         break;
      if(attempt==0)
         Sleep(150);
   }
   if(status!=200)
   {
      string signer_rejection=CharArrayToString(response_body,0,WHOLE_ARRAY,CP_UTF8);
      if(StringLen(signer_rejection)>500) signer_rejection=StringSubstr(signer_rejection,0,500);
      string failure_kind=(status==-1 || status==1001 ? "transport" : "signer_http");
      PrintFormat("KITT local signer %s failure: status=%d last_error=%d request_bytes=%d reason=%s",
                  failure_kind,status,request_error,ArraySize(request_body),signer_rejection);
      return false;
   }
   hex_digest=CharArrayToString(response_body,0,WHOLE_ARRAY,CP_UTF8);
   StringTrimLeft(hex_digest); StringTrimRight(hex_digest);
   return StringLen(hex_digest)==64;
}

string DetectBrokerCode()
{
   string identity=AccountInfoString(ACCOUNT_SERVER)+" "+AccountInfoString(ACCOUNT_COMPANY);
   StringToLower(identity);
   if(StringFind(identity,"headway")>=0 || StringFind(identity,"jarocel")>=0) return "HEADWAY";
   if(StringFind(identity,"exness")>=0) return "EXNESS";
   return "";
}

bool IsFinitePositive(const double value)
{
   return MathIsValidNumber(value) && value > 0.0;
}

bool GetBrokerTradeSessionState(const string symbol, bool &known, bool &is_open)
{
   known = false;
   is_open = false;
   datetime server_now = TimeTradeServer();
   if(server_now <= 0)
      return false;

   MqlDateTime now_parts;
   if(!TimeToStruct(server_now, now_parts))
      return false;
   int now_seconds = now_parts.hour * 3600 + now_parts.min * 60 + now_parts.sec;

   for(int day = 0; day < 7; day++)
   {
      for(uint session_index = 0; session_index < 16; session_index++)
      {
         datetime session_from = 0;
         datetime session_to = 0;
         if(!SymbolInfoSessionTrade(symbol, (ENUM_DAY_OF_WEEK)day,
                                    session_index, session_from, session_to))
            break;

         known = true;
         MqlDateTime from_parts;
         MqlDateTime to_parts;
         if(!TimeToStruct(session_from, from_parts) ||
            !TimeToStruct(session_to, to_parts))
            continue;

         int from_seconds = from_parts.hour * 3600 + from_parts.min * 60 + from_parts.sec;
         int to_seconds = to_parts.hour * 3600 + to_parts.min * 60 + to_parts.sec;

         if(from_seconds == to_seconds)
         {
            if(now_parts.day_of_week == day)
               is_open = true;
         }
         else if(from_seconds < to_seconds)
         {
            if(now_parts.day_of_week == day &&
               now_seconds >= from_seconds && now_seconds < to_seconds)
               is_open = true;
         }
         else
         {
            int next_day = (day + 1) % 7;
            if((now_parts.day_of_week == day && now_seconds >= from_seconds) ||
               (now_parts.day_of_week == next_day && now_seconds < to_seconds))
               is_open = true;
         }
         if(is_open)
            return true;
      }
   }
   return known;
}

string BuildMarketSessionSnapshot(const string canonical_symbol, const string broker_symbol)
{
   // Independent of SymbolInfoTick(): a silent quote feed during a scheduled
   // daily break must not erase the broker's authoritative session schedule.
   if(broker_symbol == "" || !SymbolSelect(broker_symbol, true))
      return "";
   datetime server_now = TimeTradeServer();
   if(server_now <= 0)
      return "";
   bool known = false;
   bool is_open = false;
   GetBrokerTradeSessionState(broker_symbol, known, is_open);
   long symbol_trade_mode = 0;
   SymbolInfoInteger(broker_symbol, SYMBOL_TRADE_MODE, symbol_trade_mode);
   long server_time_msc = ((long)server_now - g_server_utc_offset_seconds) * 1000;
   if(server_time_msc <= 0)
      return "";
   return "{" +
      "\"symbol\":\"" + JsonEscape(canonical_symbol) + "\"," +
      "\"broker_symbol\":\"" + JsonEscape(broker_symbol) + "\"," +
      "\"schedule_known\":" + (known ? "true" : "false") + "," +
      "\"session_open\":" + (known ? (is_open ? "true" : "false") : "null") + "," +
      "\"server_time_msc\":" + IntegerToString(server_time_msc) + "," +
      "\"symbol_trade_mode\":" + IntegerToString(symbol_trade_mode) + "," +
      "\"schedule_source\":\"MT5_SYMBOL_SESSIONS\"" +
      "}";
}

string BuildInstrumentSnapshot(const string canonical_symbol, const string broker_symbol)
{
   if(broker_symbol == "" || !SymbolSelect(broker_symbol, true))
      return "";

   MqlTick tick;
   if(!SymbolInfoTick(broker_symbol, tick))
      return "";

   double point = SymbolInfoDouble(broker_symbol, SYMBOL_POINT);
   double tick_size = SymbolInfoDouble(broker_symbol, SYMBOL_TRADE_TICK_SIZE);
   double tick_value = SymbolInfoDouble(broker_symbol, SYMBOL_TRADE_TICK_VALUE);
   double tick_value_profit = SymbolInfoDouble(broker_symbol, SYMBOL_TRADE_TICK_VALUE_PROFIT);
   double tick_value_loss = SymbolInfoDouble(broker_symbol, SYMBOL_TRADE_TICK_VALUE_LOSS);
   double contract_size = SymbolInfoDouble(broker_symbol, SYMBOL_TRADE_CONTRACT_SIZE);
   string currency_profit = SymbolInfoString(broker_symbol, SYMBOL_CURRENCY_PROFIT);
   string currency_margin = SymbolInfoString(broker_symbol, SYMBOL_CURRENCY_MARGIN);
   double volume_min = SymbolInfoDouble(broker_symbol, SYMBOL_VOLUME_MIN);
   double volume_max = SymbolInfoDouble(broker_symbol, SYMBOL_VOLUME_MAX);
   double volume_step = SymbolInfoDouble(broker_symbol, SYMBOL_VOLUME_STEP);
   double reference_volume = MathMax(1.0, volume_min);
   if(reference_volume > volume_max)
      reference_volume = volume_max;
   double margin_per_lot_buy = 0.0;
   double margin_per_lot_sell = 0.0;
   bool margin_buy_ok = reference_volume > 0.0 &&
      OrderCalcMargin(ORDER_TYPE_BUY, broker_symbol, reference_volume, tick.ask, margin_per_lot_buy);
   bool margin_sell_ok = reference_volume > 0.0 &&
      OrderCalcMargin(ORDER_TYPE_SELL, broker_symbol, reference_volume, tick.bid, margin_per_lot_sell);
   if(margin_buy_ok)
      margin_per_lot_buy /= reference_volume;
   if(margin_sell_ok)
      margin_per_lot_sell /= reference_volume;

   if(!IsFinitePositive(tick.bid) || !IsFinitePositive(tick.ask) || tick.ask < tick.bid ||
      !IsFinitePositive(point) || !IsFinitePositive(tick_size) ||
      !IsFinitePositive(tick_value) || !IsFinitePositive(volume_min) ||
      !IsFinitePositive(volume_max) || !IsFinitePositive(volume_step) ||
      tick.time_msc <= 0 || volume_min > volume_max || volume_step > volume_max)
      return "";

   long digits = 0;
   long trade_mode = 0;
   long visible = 0;
   SymbolInfoInteger(broker_symbol, SYMBOL_DIGITS, digits);
   SymbolInfoInteger(broker_symbol, SYMBOL_TRADE_MODE, trade_mode);
   SymbolInfoInteger(broker_symbol, SYMBOL_VISIBLE, visible);

   long utc_tick_time_msc = tick.time_msc - (g_server_utc_offset_seconds * 1000);
   bool trade_session_known = false;
   bool trade_session_open = false;
   GetBrokerTradeSessionState(broker_symbol, trade_session_known, trade_session_open);
   string trade_session_open_json = trade_session_known
      ? (trade_session_open ? "true" : "false")
      : "null";

   return "{" +
      "\"symbol\":\"" + JsonEscape(canonical_symbol) + "\"," +
      "\"broker_symbol\":\"" + JsonEscape(broker_symbol) + "\"," +
      "\"bid\":" + DoubleToString(tick.bid, (int)digits) + "," +
      "\"ask\":" + DoubleToString(tick.ask, (int)digits) + "," +
      "\"tick_time_msc\":" + IntegerToString(utc_tick_time_msc) + "," +
      "\"digits\":" + IntegerToString(digits) + "," +
      "\"point\":" + DoubleToString(point, 10) + "," +
      "\"trade_tick_size\":" + DoubleToString(tick_size, 10) + "," +
      "\"trade_tick_value\":" + DoubleToString(tick_value, 10) + "," +
      "\"trade_tick_value_profit\":" + (IsFinitePositive(tick_value_profit) ? DoubleToString(tick_value_profit, 10) : "null") + "," +
      "\"trade_tick_value_loss\":" + (IsFinitePositive(tick_value_loss) ? DoubleToString(tick_value_loss, 10) : "null") + "," +
      "\"contract_size\":" + (IsFinitePositive(contract_size) ? DoubleToString(contract_size, 4) : "null") + "," +
      "\"margin_per_lot_buy\":" + (margin_buy_ok && IsFinitePositive(margin_per_lot_buy) ? DoubleToString(margin_per_lot_buy, 4) : "null") + "," +
      "\"margin_per_lot_sell\":" + (margin_sell_ok && IsFinitePositive(margin_per_lot_sell) ? DoubleToString(margin_per_lot_sell, 4) : "null") + "," +
      "\"currency_profit\":" + (currency_profit != "" ? "\"" + JsonEscape(currency_profit) + "\"" : "null") + "," +
      "\"currency_margin\":" + (currency_margin != "" ? "\"" + JsonEscape(currency_margin) + "\"" : "null") + "," +
      "\"volume_min\":" + DoubleToString(volume_min, 8) + "," +
      "\"volume_max\":" + DoubleToString(volume_max, 8) + "," +
      "\"volume_step\":" + DoubleToString(volume_step, 8) + "," +
      "\"trade_mode\":" + IntegerToString(trade_mode) + "," +
      "\"visible\":" + (visible != 0 ? "true" : "false") + "," +
      "\"trade_session_known\":" + (trade_session_known ? "true" : "false") + "," +
      "\"trade_session_open\":" + trade_session_open_json +
      "}";
}

string DealHistoryCursorPrefix();

int CandleBackfillMaximumShift()
{
   int latest_bars = MathMax(30, MathMin(CandleHistoryBars, 500));
   int maximum_history = MathMax(500, MathMin(CandleBackfillMaxBars, 50000));
   return latest_bars + maximum_history;
}

int LoadCandleBackfillCursor(const int symbol_index)
{
   if(symbol_index < 0 || symbol_index > 1)
      return -1;
   if(g_candle_backfill_next_shift[symbol_index] > 0)
      return g_candle_backfill_next_shift[symbol_index];

   int first_shift = MathMax(30, MathMin(CandleHistoryBars, 500)) + 1;
   string prefix = DealHistoryCursorPrefix();
   if(prefix == "")
      return first_shift;
   string key = prefix + (symbol_index == 0 ? "_EU" : "_XA");
   if(GlobalVariableCheck(key))
   {
      int saved_shift = (int)GlobalVariableGet(key);
      if(saved_shift == -1)
         g_candle_backfill_next_shift[symbol_index] = -1;
      else if(saved_shift >= first_shift && saved_shift <= CandleBackfillMaximumShift())
         g_candle_backfill_next_shift[symbol_index] = saved_shift;
   }
   if(g_candle_backfill_next_shift[symbol_index] == 0)
      g_candle_backfill_next_shift[symbol_index] = first_shift;
   return g_candle_backfill_next_shift[symbol_index];
}

void PersistCandleBackfillCursors()
{
   string prefix = DealHistoryCursorPrefix();
   if(prefix == "")
      return;
   for(int i = 0; i < 2; i++)
   {
      if(!g_pending_candle_backfill_valid[i])
         continue;
      int next_shift = g_pending_candle_backfill_next_shift[i];
      if(next_shift > CandleBackfillMaximumShift())
         next_shift = -1;
      string key = prefix + (i == 0 ? "_EU" : "_XA");
      if(GlobalVariableSet(key, (double)next_shift) == 0)
      {
         Print("KITT bridge: historical candle cursor was not persisted; page will be replayed.");
         continue;
      }
      GlobalVariablesFlush();
      g_candle_backfill_next_shift[i] = next_shift;
      g_pending_candle_backfill_valid[i] = false;
   }
}

string BuildCandleBatch(const string canonical_symbol,
                        const string broker_symbol,
                        const ENUM_TIMEFRAMES timeframe,
                        const string timeframe_name,
                        const int start_position = 1,
                        const int requested_count = 0,
                        const int backfill_symbol_index = -1)
{
   if(broker_symbol == "" || !SymbolSelect(broker_symbol, true))
      return "";

   int bars_to_copy = (requested_count > 0 ? requested_count : CandleHistoryBars);
   bars_to_copy = MathMax(30, MathMin(bars_to_copy, 500));
   MqlRates rates[];
   ArraySetAsSeries(rates, false);
   int copied = CopyRates(broker_symbol, timeframe, start_position, bars_to_copy, rates);
   if(copied < 30)
      return "";

   string candles = "[";
   int emitted = 0;
   long previous_timestamp = 0;
   long utc_now = (long)TimeGMT();
   if(utc_now <= 0)
      return "";

   bool page_integrity = true;
   for(int i = 0; i < copied; i++)
   {
      // MT5 history can contain a malformed bar with a far-future server
      // timestamp. Never forward it to KITT or let it poison the live feed.
      // The API independently enforces the same future-time boundary.
      long utc_timestamp = (long)rates[i].time - g_server_utc_offset_seconds;
      if(utc_timestamp <= previous_timestamp ||
         utc_timestamp > utc_now + 60 ||
         !IsFinitePositive(rates[i].open) ||
         !IsFinitePositive(rates[i].high) ||
         !IsFinitePositive(rates[i].low) ||
         !IsFinitePositive(rates[i].close) ||
         !MathIsValidNumber((double)rates[i].tick_volume) ||
         rates[i].high < MathMax(MathMax(rates[i].open, rates[i].close), rates[i].low) ||
         rates[i].low > MathMin(MathMin(rates[i].open, rates[i].close), rates[i].high))
      {
         page_integrity = false;
         continue;
      }

      previous_timestamp = utc_timestamp;
      if(emitted > 0)
         candles += ",";
      candles += "{" +
          "\"timestamp\":" + IntegerToString(utc_timestamp) + "," +
          "\"open\":" + DoubleToString(rates[i].open, 10) + "," +
          "\"high\":" + DoubleToString(rates[i].high, 10) + "," +
          "\"low\":" + DoubleToString(rates[i].low, 10) + "," +
          "\"close\":" + DoubleToString(rates[i].close, 10) + "," +
          "\"volume\":" + DoubleToString((double)rates[i].tick_volume, 0) +
          "}";
       emitted++;
   }
   candles += "]";

   if(emitted < 30)
      return "";

   if(backfill_symbol_index >= 0 && backfill_symbol_index < 2 &&
      copied == bars_to_copy && page_integrity)
   {
      g_pending_candle_backfill_next_shift[backfill_symbol_index] = start_position + copied;
      g_pending_candle_backfill_valid[backfill_symbol_index] = true;
   }

   return "{" +
      "\"symbol\":\"" + canonical_symbol + "\"," +
      "\"timeframe\":\"" + timeframe_name + "\"," +
      "\"candles\":" + candles +
      "}";
}

string CanonicalSymbolForBroker(const string broker_symbol);
void AppendJsonItem(string &array_json, const string item, int &count);

string DealEntryName(const long entry_type)
{
   if(entry_type == DEAL_ENTRY_IN)
      return "IN";
   if(entry_type == DEAL_ENTRY_OUT)
      return "OUT";
   if(entry_type == DEAL_ENTRY_INOUT)
      return "INOUT";
   if(entry_type == DEAL_ENTRY_OUT_BY)
      return "OUT_BY";
   return "";
}

string DealHistoryServerKey()
{
   string raw_server = AccountInfoString(ACCOUNT_SERVER);
   uchar server_bytes[];
   uchar empty_key[];
   uchar digest[];
   ArrayResize(empty_key, 0);
   if(raw_server == "" || !StringToUtf8Bytes(raw_server, server_bytes) ||
      CryptEncode(CRYPT_HASH_SHA256, server_bytes, empty_key, digest) <= 0)
      return "";
   // A fixed digest avoids collisions caused by truncating long server names
   // that share the same leading characters.
   return StringSubstr(HexEncode(digest), 0, 16);
}

string DealHistoryCursorPrefix()
{
   long login = AccountInfoInteger(ACCOUNT_LOGIN);
   string server_key = DealHistoryServerKey();
   if(login <= 0 || server_key == "")
      return "";
   // MT5 terminal global-variable names are limited to 63 characters.
   // Cursor suffixes add two characters, so reserve those bytes as well.
   string prefix = "KITT_DH_" + BrokerCode + "_" + IntegerToString(login) + "_";
   int max_server_length = 60 - StringLen(prefix);
   if(max_server_length < 1)
      return "";
   if(StringLen(server_key) > max_server_length)
      server_key = StringSubstr(server_key, 0, max_server_length);
   return prefix + server_key;
}

void LoadDealHistoryCursor(long &cursor_time_msc, long &cursor_ticket)
{
   string prefix = DealHistoryCursorPrefix();
   cursor_time_msc = 0;
   cursor_ticket = 0;
   if(prefix == "")
      return;
   string valid_key = prefix + "_V";
   string time_key = prefix + "_T";
   string ticket_key = prefix + "_D";
   cursor_ticket = 0;
   // The validity marker makes the two-value checkpoint crash-safe. An
   // interrupted write is discarded and safely replayed from the bootstrap window.
   if(!GlobalVariableCheck(valid_key) || GlobalVariableGet(valid_key) != 1.0 ||
      !GlobalVariableCheck(time_key) || !GlobalVariableCheck(ticket_key))
      return;
   cursor_time_msc = (long)GlobalVariableGet(time_key);
   cursor_ticket = (long)GlobalVariableGet(ticket_key);
   if(cursor_time_msc <= 0 || cursor_ticket <= 0)
   {
      cursor_time_msc = 0;
      cursor_ticket = 0;
   }
}

void PersistDealHistoryCursor()
{
   if(!g_pending_deal_cursor_valid ||
      g_pending_deal_cursor_time_msc <= 0 ||
      g_pending_deal_cursor_ticket <= 0)
      return;

   string prefix = DealHistoryCursorPrefix();
   if(prefix == "")
   {
      Print("KITT bridge: account/server cursor identity unavailable; checkpoint was not changed.");
      return;
   }
   string valid_key = prefix + "_V";
   string time_key = prefix + "_T";
   string ticket_key = prefix + "_D";

   // Invalidate and flush first. If MT5 exits during the update, the next
   // startup replays rather than trusting a half-written cursor.
   datetime invalidated = GlobalVariableSet(valid_key, 0.0);
   if(invalidated == 0)
   {
      Print("KITT bridge: unable to invalidate deal-history cursor; checkpoint was not changed.");
      return;
   }
   GlobalVariablesFlush();
   datetime ticket_written = GlobalVariableSet(ticket_key, (double)g_pending_deal_cursor_ticket);
   datetime time_written = GlobalVariableSet(time_key, (double)g_pending_deal_cursor_time_msc);
   if(ticket_written == 0 || time_written == 0)
   {
      GlobalVariableSet(valid_key, 0.0);
      GlobalVariablesFlush();
      Print("KITT bridge: deal-history cursor persistence failed; history will be replayed.");
      return;
   }
   GlobalVariableSet(valid_key, 1.0);
   GlobalVariablesFlush();
}

// Independent rotating historical audit. Each heartbeat processes one bounded
// 24-hour window page; dense windows resume by (time_msc,ticket). Once the
// configured horizon is fully traversed, the next cycle starts at the rolling
// horizon again so late-arriving old-time deals can be discovered.
void LoadDealHistoryAuditCursor(long &window_start,
                                long &page_time_msc,
                                long &page_ticket)
{
   string prefix = DealHistoryCursorPrefix();
   window_start = 0;
   page_time_msc = 0;
   page_ticket = 0;
   if(prefix == "")
      return;

   string valid_key = prefix + "_AV";
   string start_key = prefix + "_AS";
   string time_key = prefix + "_AT";
   string ticket_key = prefix + "_AD";
   if(!GlobalVariableCheck(valid_key) || GlobalVariableGet(valid_key) != 1.0 ||
      !GlobalVariableCheck(start_key) || !GlobalVariableCheck(time_key) ||
      !GlobalVariableCheck(ticket_key))
      return;

   window_start = (long)GlobalVariableGet(start_key);
   page_time_msc = (long)GlobalVariableGet(time_key);
   page_ticket = (long)GlobalVariableGet(ticket_key);
   if(window_start <= 0 || page_time_msc < 0 || page_ticket < 0 ||
      ((page_time_msc == 0) != (page_ticket == 0)))
   {
      window_start = 0;
      page_time_msc = 0;
      page_ticket = 0;
   }
}

void PersistDealHistoryAuditCursor()
{
   if(!g_pending_audit_cursor_valid || g_pending_audit_window_start <= 0)
      return;

   string prefix = DealHistoryCursorPrefix();
   if(prefix == "")
   {
      Print("KITT bridge: audit account/server identity unavailable; audit checkpoint was not changed.");
      return;
   }

   string valid_key = prefix + "_AV";
   string start_key = prefix + "_AS";
   string time_key = prefix + "_AT";
   string ticket_key = prefix + "_AD";
   if(GlobalVariableSet(valid_key, 0.0) == 0)
   {
      Print("KITT bridge: unable to invalidate audit checkpoint; audit page will be replayed.");
      return;
   }
   GlobalVariablesFlush();

   datetime start_written = GlobalVariableSet(start_key, (double)g_pending_audit_window_start);
   datetime time_written = GlobalVariableSet(time_key, (double)g_pending_audit_page_time_msc);
   datetime ticket_written = GlobalVariableSet(ticket_key, (double)g_pending_audit_page_ticket);
   if(start_written == 0 || time_written == 0 || ticket_written == 0)
   {
      GlobalVariableSet(valid_key, 0.0);
      GlobalVariablesFlush();
      Print("KITT bridge: audit checkpoint persistence failed; page will be replayed.");
      return;
   }
   GlobalVariableSet(valid_key, 1.0);
   GlobalVariablesFlush();
}

struct KITTDealHistoryRef
{
   long time_msc;
   ulong ticket;
};

void SortKITTDealHistoryRefs(KITTDealHistoryRef &items[], int left, int right)
{
   int i = left;
   int j = right;
   long pivot_time = items[(left + right) / 2].time_msc;
   ulong pivot_ticket = items[(left + right) / 2].ticket;

   while(i <= j)
   {
      while(items[i].time_msc < pivot_time ||
            (items[i].time_msc == pivot_time && items[i].ticket < pivot_ticket))
         i++;
      while(items[j].time_msc > pivot_time ||
            (items[j].time_msc == pivot_time && items[j].ticket > pivot_ticket))
         j--;
      if(i <= j)
      {
         KITTDealHistoryRef temporary = items[i];
         items[i] = items[j];
         items[j] = temporary;
         i++;
         j--;
      }
   }

   if(left < j)
      SortKITTDealHistoryRefs(items, left, j);
   if(i < right)
      SortKITTDealHistoryRefs(items, i, right);
}


string BuildAuditDealHistorySnapshot(bool &truncated)
{
   truncated = true;
   g_pending_audit_cursor_valid = false;
   g_pending_audit_window_start = 0;
   g_pending_audit_page_time_msc = 0;
   g_pending_audit_page_ticket = 0;

   string deals = "[";
   int deal_count = 0;
   long window_start = 0;
   long page_time_msc = 0;
   long page_ticket = 0;
   LoadDealHistoryAuditCursor(window_start, page_time_msc, page_ticket);

   datetime now_time = TimeCurrent();
   int lookback_hours = MathMax(1, DealHistoryLookbackHours);
   long horizon_start = (long)now_time - ((long)lookback_hours * 3600);
   if(horizon_start < 0)
      horizon_start = 0;
   if(window_start <= 0 || window_start > (long)now_time)
   {
      window_start = horizon_start;
      page_time_msc = 0;
      page_ticket = 0;
   }

   const long window_seconds = 24 * 60 * 60;
   long window_end = window_start + window_seconds - 1;
   if(window_end > (long)now_time)
      window_end = (long)now_time;

   g_pending_audit_window_start = window_start;
   g_pending_audit_page_time_msc = page_time_msc;
   g_pending_audit_page_ticket = page_ticket;
   g_pending_audit_cursor_valid = true;

   if(now_time <= 0 || window_end < window_start ||
      !HistorySelect((datetime)window_start, (datetime)window_end))
   {
      deals += "]";
      return deals;
   }

   int total = HistoryDealsTotal();
   bool page_incomplete = false;
   KITTDealHistoryRef history_refs[];
   if(ArrayResize(history_refs, total) < 0)
   {
      deals += "]";
      return deals;
   }

   int history_ref_count = 0;
   // The platform API documents indexed history access, but does not promise
   // chronological index order. Build and sort an explicit (time, ticket) page.
   for(int i = 0; i < total; i++)
   {
      ulong ticket = HistoryDealGetTicket(i);
      if(ticket == 0)
      {
         page_incomplete = true;
         break;
      }

      long time_msc = HistoryDealGetInteger(ticket, DEAL_TIME_MSC);
      if(time_msc <= 0)
      {
         page_incomplete = true;
         break;
      }
      if(time_msc < window_start * 1000 ||
         time_msc > window_end * 1000 + 999)
         continue;

      history_refs[history_ref_count].time_msc = time_msc;
      history_refs[history_ref_count].ticket = ticket;
      history_ref_count++;
   }

   if(!page_incomplete && history_ref_count > 1)
      SortKITTDealHistoryRefs(history_refs, 0, history_ref_count - 1);

   for(int i = 0; i < history_ref_count && !page_incomplete; i++)
   {
      ulong ticket = history_refs[i].ticket;
      long time_msc = history_refs[i].time_msc;
      if(page_time_msc > 0 &&
         (time_msc < page_time_msc ||
          (time_msc == page_time_msc && (long)ticket <= page_ticket)))
         continue;

      string broker_symbol = HistoryDealGetString(ticket, DEAL_SYMBOL);
      string canonical_symbol = CanonicalSymbolForBroker(broker_symbol);
      if(canonical_symbol == "")
         continue;

      long deal_type = HistoryDealGetInteger(ticket, DEAL_TYPE);
      if(deal_type != DEAL_TYPE_BUY && deal_type != DEAL_TYPE_SELL)
         continue;

      string direction = (deal_type == DEAL_TYPE_BUY ? "BUY" : "SELL");
      string entry = DealEntryName(HistoryDealGetInteger(ticket, DEAL_ENTRY));
      double volume = HistoryDealGetDouble(ticket, DEAL_VOLUME);
      double price = HistoryDealGetDouble(ticket, DEAL_PRICE);
      double profit = HistoryDealGetDouble(ticket, DEAL_PROFIT);
      double commission = HistoryDealGetDouble(ticket, DEAL_COMMISSION);
      double swap = HistoryDealGetDouble(ticket, DEAL_SWAP);
      double fee = HistoryDealGetDouble(ticket, DEAL_FEE);
      long position_id = HistoryDealGetInteger(ticket, DEAL_POSITION_ID);
      long magic = HistoryDealGetInteger(ticket, DEAL_MAGIC);
      string comment = HistoryDealGetString(ticket, DEAL_COMMENT);

      if(entry == "" || !IsFinitePositive(volume) || !IsFinitePositive(price) ||
         !MathIsValidNumber(profit) || !MathIsValidNumber(commission) ||
         !MathIsValidNumber(swap) || !MathIsValidNumber(fee) || position_id <= 0)
      {
         page_incomplete = true;
         break;
      }

      // The 501st relevant deal proves another page is required. Do not
      // checkpoint it; the next heartbeat resumes after the 500th accepted item.
      if(deal_count >= 500)
      {
         page_incomplete = true;
         break;
      }

      long utc_time_msc = time_msc - (g_server_utc_offset_seconds * 1000);
      string item = "{" +
         "\"ticket\":\"" + IntegerToString((long)ticket) + "\"," +
         "\"position_id\":\"" + IntegerToString(position_id) + "\"," +
         "\"symbol\":\"" + canonical_symbol + "\"," +
         "\"direction\":\"" + direction + "\"," +
         "\"entry\":\"" + entry + "\"," +
         "\"volume\":" + DoubleToString(volume, 8) + "," +
         "\"price\":" + DoubleToString(price, 10) + "," +
         "\"profit\":" + DoubleToString(profit, 2) + "," +
         "\"commission\":" + DoubleToString(commission, 2) + "," +
         "\"swap\":" + DoubleToString(swap, 2) + "," +
         "\"fee\":" + DoubleToString(fee, 2) + "," +
         "\"magic\":" + IntegerToString(magic) + "," +
         "\"comment\":\"" + JsonEscape(comment) + "\"," +
         "\"time_msc\":" + IntegerToString(utc_time_msc) +
         "}";
      AppendJsonItem(deals, item, deal_count);
      g_pending_audit_page_time_msc = time_msc;
      g_pending_audit_page_ticket = (long)ticket;
   }

   if(!page_incomplete)
   {
      // This window is fully traversed. Move to the next disjoint second;
      // if this was the newest window, the configured rolling audit cycle is done.
      long next_start = window_end + 1;
      if(next_start > (long)now_time)
      {
         truncated = false;
         next_start = horizon_start;
         g_pending_audit_page_time_msc = 0;
         g_pending_audit_page_ticket = 0;
      }
      else
      {
         g_pending_audit_page_time_msc = 0;
         g_pending_audit_page_ticket = 0;
      }
      g_pending_audit_window_start = next_start;
   }

   deals += "]";
   return deals;
}


string BuildDealHistorySnapshot(bool &truncated)
{
   truncated = false;
   g_pending_deal_cursor_valid = false;
   g_pending_deal_cursor_time_msc = 0;
   g_pending_deal_cursor_ticket = 0;

   string deals = "[";
   int deal_count = 0;
   int eligible_count = 0;
   long cursor_time_msc = 0;
   long cursor_ticket = 0;
   LoadDealHistoryCursor(cursor_time_msc, cursor_ticket);

   datetime to_time = TimeCurrent();
   int lookback_hours = MathMax(1, DealHistoryLookbackHours);
   datetime from_time = (cursor_time_msc > 0
      ? (datetime)(cursor_time_msc / 1000) - 1
      : to_time - lookback_hours * 3600);
   if(from_time < 0)
      from_time = 0;
   if(to_time <= 0 || !HistorySelect(from_time, to_time))
   {
      truncated = true;
      deals += "]";
      return deals;
   }

   int total = HistoryDealsTotal();
   KITTDealHistoryRef history_refs[];
   if(ArrayResize(history_refs, total) < 0)
   {
      truncated = true;
      deals += "]";
      return deals;
   }

   int history_ref_count = 0;
   for(int i = 0; i < total; i++)
   {
      ulong ticket = HistoryDealGetTicket(i);
      if(ticket == 0)
      {
         // A failed history read can hide a relevant deal. Stop before the
         // cursor advances so the next heartbeat retries this exact window.
         truncated = true;
         break;
      }

      long time_msc = HistoryDealGetInteger(ticket, DEAL_TIME_MSC);
      if(time_msc <= 0)
      {
         truncated = true;
         break;
      }
      history_refs[history_ref_count].time_msc = time_msc;
      history_refs[history_ref_count].ticket = ticket;
      history_ref_count++;
   }

   // Do not process a partial index snapshot: an unreadable row could sort
   // before or after the last item and make a cursor advance unsafe.
   if(truncated)
   {
      deals += "]";
      return deals;
   }
   if(history_ref_count > 1)
      SortKITTDealHistoryRefs(history_refs, 0, history_ref_count - 1);

   for(int i = 0; i < history_ref_count; i++)
   {
      ulong ticket = history_refs[i].ticket;
      long time_msc = history_refs[i].time_msc;
      if(cursor_time_msc > 0 &&
         (time_msc < cursor_time_msc ||
          (time_msc == cursor_time_msc && (long)ticket <= cursor_ticket)))
         continue;

      string broker_symbol = HistoryDealGetString(ticket, DEAL_SYMBOL);
      string canonical_symbol = CanonicalSymbolForBroker(broker_symbol);
      if(canonical_symbol == "")
         continue;

      long deal_type = HistoryDealGetInteger(ticket, DEAL_TYPE);
      if(deal_type != DEAL_TYPE_BUY && deal_type != DEAL_TYPE_SELL)
         continue;
      string direction = (deal_type == DEAL_TYPE_BUY ? "BUY" : "SELL");
      string entry = DealEntryName(HistoryDealGetInteger(ticket, DEAL_ENTRY));
      if(entry == "")
      {
         // A supported-symbol trade deal with an unknown entry classification
         // cannot be safely omitted from the position lifecycle.
         truncated = true;
         break;
      }

      double volume = HistoryDealGetDouble(ticket, DEAL_VOLUME);
      double price = HistoryDealGetDouble(ticket, DEAL_PRICE);
      double profit = HistoryDealGetDouble(ticket, DEAL_PROFIT);
      double commission = HistoryDealGetDouble(ticket, DEAL_COMMISSION);
      double swap = HistoryDealGetDouble(ticket, DEAL_SWAP);
      double fee = HistoryDealGetDouble(ticket, DEAL_FEE);
      long position_id = HistoryDealGetInteger(ticket, DEAL_POSITION_ID);
      long magic = HistoryDealGetInteger(ticket, DEAL_MAGIC);
      string comment = HistoryDealGetString(ticket, DEAL_COMMENT);

      if(!IsFinitePositive(volume) || !IsFinitePositive(price) ||
         !MathIsValidNumber(profit) || !MathIsValidNumber(commission) ||
         !MathIsValidNumber(swap) || !MathIsValidNumber(fee) ||
         position_id <= 0)
      {
         // Do not advance past a relevant but malformed broker deal.
         // Stop this batch so the next retry cannot skip its history.
         truncated = true;
         break;
      }

      eligible_count++;
      if(deal_count >= 500)
      {
         truncated = true;
         continue;
      }

      long utc_time_msc = time_msc - (g_server_utc_offset_seconds * 1000);
      string item = "{" +
         "\"ticket\":\"" + IntegerToString((long)ticket) + "\"," +
         "\"position_id\":\"" + IntegerToString(position_id) + "\"," +
         "\"symbol\":\"" + canonical_symbol + "\"," +
         "\"direction\":\"" + direction + "\"," +
         "\"entry\":\"" + entry + "\"," +
         "\"volume\":" + DoubleToString(volume, 8) + "," +
         "\"price\":" + DoubleToString(price, 10) + "," +
         "\"profit\":" + DoubleToString(profit, 2) + "," +
         "\"commission\":" + DoubleToString(commission, 2) + "," +
         "\"swap\":" + DoubleToString(swap, 2) + "," +
         "\"fee\":" + DoubleToString(fee, 2) + "," +
         "\"magic\":" + IntegerToString(magic) + "," +
         "\"comment\":\"" + JsonEscape(comment) + "\"," +
         "\"time_msc\":" + IntegerToString(utc_time_msc) +
         "}";
      AppendJsonItem(deals, item, deal_count);
      g_pending_deal_cursor_time_msc = time_msc;
      g_pending_deal_cursor_ticket = (long)ticket;
      g_pending_deal_cursor_valid = true;
   }

   if(eligible_count > 500)
      truncated = true;
   deals += "]";
   return deals;
}

string CanonicalSymbolForBroker(const string broker_symbol)
{
   if(broker_symbol == EurUsdSymbol)
      return "EURUSD";
   if(broker_symbol == XauUsdSymbol)
      return "XAUUSD";
   return "";
}

string BuildPositionSnapshot(bool &truncated)
{
   truncated = false;
   string positions = "[";
   int position_count = 0;
   // Scan the full terminal position list so the truncation flag reflects
   // eligible KITT instruments, not unrelated symbols on the same account.
   for(int i = 0; i < PositionsTotal(); i++)
   {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0 || !PositionSelectByTicket(ticket))
      {
         // A failed read means this snapshot cannot prove that every open
         // position was observed. Never advertise it as complete.
         truncated = true;
         continue;
      }

      string broker_symbol = PositionGetString(POSITION_SYMBOL);
      string canonical_symbol = CanonicalSymbolForBroker(broker_symbol);
      if(canonical_symbol == "")
         continue;

      long position_type = PositionGetInteger(POSITION_TYPE);
      if(position_type != POSITION_TYPE_BUY && position_type != POSITION_TYPE_SELL)
      {
         // A supported-instrument position with an unknown type is omitted
         // from the payload, so closure reconciliation must remain blocked.
         truncated = true;
         continue;
      }
      if(position_count >= 500)
      {
         truncated = true;
         continue;
      }

      double volume = PositionGetDouble(POSITION_VOLUME);
      double price_open = PositionGetDouble(POSITION_PRICE_OPEN);
      double price_current = PositionGetDouble(POSITION_PRICE_CURRENT);
      double profit = PositionGetDouble(POSITION_PROFIT);
      double swap = PositionGetDouble(POSITION_SWAP);
      double stop_loss = PositionGetDouble(POSITION_SL);
      double take_profit = PositionGetDouble(POSITION_TP);
      long opened_at = PositionGetInteger(POSITION_TIME_MSC);
      long position_id = PositionGetInteger(POSITION_IDENTIFIER);
      long magic = PositionGetInteger(POSITION_MAGIC);
      string comment = PositionGetString(POSITION_COMMENT);
      long digits = 0;
      bool digits_valid = SymbolInfoInteger(broker_symbol, SYMBOL_DIGITS, digits);

      if(!IsFinitePositive(volume) || !IsFinitePositive(price_open) ||
         !IsFinitePositive(price_current) || !MathIsValidNumber(profit) ||
         !MathIsValidNumber(swap) || !MathIsValidNumber(stop_loss) ||
         !MathIsValidNumber(take_profit) || stop_loss < 0.0 || take_profit < 0.0 ||
         opened_at <= 0 || position_id <= 0 || !digits_valid || digits < 0 || digits > 10)
      {
         // Do not silently drop malformed supported positions: a partial
         // exit in deal history must not be mistaken for a final closure.
         truncated = true;
         continue;
      }

      long utc_opened_at = opened_at - (g_server_utc_offset_seconds * 1000);
      string direction = (position_type == POSITION_TYPE_BUY ? "BUY" : "SELL");
      string sl_json = (stop_loss > 0.0 ? DoubleToString(stop_loss, (int)digits) : "null");
      string tp_json = (take_profit > 0.0 ? DoubleToString(take_profit, (int)digits) : "null");

      string item = "{" +
         "\"ticket\":\"" + IntegerToString((long)ticket) + "\"," +
         "\"position_id\":\"" + IntegerToString(position_id) + "\"," +
         "\"symbol\":\"" + canonical_symbol + "\"," +
         "\"direction\":\"" + direction + "\"," +
         "\"volume\":" + DoubleToString(volume, 8) + "," +
         "\"price_open\":" + DoubleToString(price_open, (int)digits) + "," +
         "\"price_current\":" + DoubleToString(price_current, (int)digits) + "," +
         "\"profit\":" + DoubleToString(profit, 2) + "," +
         "\"swap\":" + DoubleToString(swap, 2) + "," +
         "\"stop_loss\":" + sl_json + "," +
         "\"take_profit\":" + tp_json + "," +
         "\"magic\":" + IntegerToString(magic) + "," +
         "\"comment\":\"" + JsonEscape(comment) + "\"," +
         "\"opened_at_msc\":" + IntegerToString(utc_opened_at) +
         "}";
      AppendJsonItem(positions, item, position_count);
   }
   positions += "]";
   return positions;
}

void AppendJsonItem(string &array_json, const string item, int &count)
{
   if(item == "")
      return;
   if(count > 0)
      array_json += ",";
   array_json += item;
   count++;
}

string KITT_TerminalInstanceId();
bool JsonReadString(const string json, const string key, string &value);

string BuildHeartbeatPayload(const bool include_candles)
{
   // Never reuse a pending checkpoint from a payload that was not actually sent.
   // In particular, an account/server identity mismatch must not persist a
   // checkpoint prepared by a previous failed heartbeat.
   g_pending_deal_cursor_valid = false;
   g_pending_audit_cursor_valid = false;
   for(int cursor_index = 0; cursor_index < 2; cursor_index++)
      g_pending_candle_backfill_valid[cursor_index] = false;

   bool terminal_connected = (bool)TerminalInfoInteger(TERMINAL_CONNECTED);
   long actual_login = AccountInfoInteger(ACCOUNT_LOGIN);
   string actual_server = AccountInfoString(ACCOUNT_SERVER);
   bool identity_matches = terminal_connected &&
      actual_login > 0 &&
      actual_server != "" && DetectBrokerCode() != "";

   string instruments = "[";
   int instrument_count = 0;
   if(identity_matches)
   {
      AppendJsonItem(instruments, BuildInstrumentSnapshot("EURUSD", EurUsdSymbol), instrument_count);
      AppendJsonItem(instruments, BuildInstrumentSnapshot("XAUUSD", XauUsdSymbol), instrument_count);
   }
   instruments += "]";

   string market_sessions = "[";
   int market_session_count = 0;
   if(identity_matches)
   {
      AppendJsonItem(market_sessions, BuildMarketSessionSnapshot("EURUSD", EurUsdSymbol), market_session_count);
      AppendJsonItem(market_sessions, BuildMarketSessionSnapshot("XAUUSD", XauUsdSymbol), market_session_count);
   }
   market_sessions += "]";

   string candle_batches = "[";
   int candle_count = 0;
   if(identity_matches && include_candles)
   {
      ENUM_TIMEFRAMES timeframes[8] = {
         PERIOD_M1, PERIOD_M5, PERIOD_M15, PERIOD_M30,
         PERIOD_H1, PERIOD_H4, PERIOD_D1, PERIOD_W1
      };
      string timeframe_names[8] = {"M1","M5","M15","M30","H1","H4","D1","W1"};
      for(int symbol_index = 0; symbol_index < 2; symbol_index++)
      {
         string canonical = (symbol_index == 0 ? "EURUSD" : "XAUUSD");
         string broker_symbol = (symbol_index == 0 ? EurUsdSymbol : XauUsdSymbol);
         for(int tf = 0; tf < 8; tf++)
         {
            string batch = BuildCandleBatch(canonical, broker_symbol, timeframes[tf], timeframe_names[tf]);
            AppendJsonItem(candle_batches, batch, candle_count);
         }
         // Backfill M5 independently from the latest 300-bar window. Each
         // accepted heartbeat advances one bounded 500-bar page per symbol.
         // A short/partial MT5 history response is replayed, never skipped.
         int backfill_shift = LoadCandleBackfillCursor(symbol_index);
         if(backfill_shift > 0)
         {
            int page_size = MathMax(30, MathMin(CandleBackfillPageBars, 500));
            string history_page = BuildCandleBatch(
               canonical, broker_symbol, PERIOD_M5, "M5",
               backfill_shift, page_size, symbol_index
            );
            AppendJsonItem(candle_batches, history_page, candle_count);
         }
      }
   }
   candle_batches += "]";

   bool trading_allowed = identity_matches &&
      (bool)AccountInfoInteger(ACCOUNT_TRADE_ALLOWED) &&
      (bool)AccountInfoInteger(ACCOUNT_TRADE_EXPERT) &&
      (bool)TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) &&
      (bool)MQLInfoInteger(MQL_TRADE_ALLOWED);

   string currency = identity_matches ? AccountInfoString(ACCOUNT_CURRENCY) : "";
   long trade_mode = identity_matches ? AccountInfoInteger(ACCOUNT_TRADE_MODE) : -1;
   string account_trade_mode = (trade_mode==ACCOUNT_TRADE_MODE_DEMO ? "DEMO" :
      trade_mode==ACCOUNT_TRADE_MODE_REAL ? "REAL" :
      trade_mode==ACCOUNT_TRADE_MODE_CONTEST ? "CONTEST" : "UNKNOWN");
   string leverage = identity_matches ? IntegerToString(AccountInfoInteger(ACCOUNT_LEVERAGE)) : "null";
   string balance = identity_matches ? DoubleToString(AccountInfoDouble(ACCOUNT_BALANCE), 2) : "null";
   string equity = identity_matches ? DoubleToString(AccountInfoDouble(ACCOUNT_EQUITY), 2) : "null";
   string used_margin = identity_matches ? DoubleToString(AccountInfoDouble(ACCOUNT_MARGIN), 2) : "null";
   string free_margin = identity_matches ? DoubleToString(AccountInfoDouble(ACCOUNT_MARGIN_FREE), 2) : "null";

   bool deal_history_truncated = false;
   bool deal_history_audit_truncated = true;
   bool positions_truncated = false;
   string positions_json = (identity_matches ? BuildPositionSnapshot(positions_truncated) : "[]");
   string deals_json = (identity_matches ? BuildDealHistorySnapshot(deal_history_truncated) : "[]");
   string audit_deals_json = (identity_matches ? BuildAuditDealHistorySnapshot(deal_history_audit_truncated) : "[]");

   return "{" +
      "\"broker\":\"" + JsonEscape(DetectBrokerCode()) + "\"," +
      "\"account_id\":\"" + JsonEscape(IntegerToString(actual_login)) + "\"," +
      "\"terminal_id\":\"" + JsonEscape(KITT_TerminalInstanceId()) + "\"," +
      "\"terminal_connected\":" + (terminal_connected ? "true" : "false") + "," +
      "\"authenticated\":" + (identity_matches ? "true" : "false") + "," +
      "\"trading_allowed\":" + (trading_allowed ? "true" : "false") + "," +
      "\"broker_entry_armed\":" + (EnableBrokerOrderExecution ? "true" : "false") + "," +
      "\"demo_entry_armed\":" + (EnableDemoOrderExecution ? "true" : "false") + "," +
      "\"live_entry_capable\":" + (EnableLiveOrderExecution ? "true" : "false") + "," +
      "\"live_long_entry_capable\":" + (EnableLiveLongExecution ? "true" : "false") + "," +
      "\"account_trade_mode\":\"" + account_trade_mode + "\"," +
      "\"account_currency\":" + (identity_matches ? "\"" + JsonEscape(currency) + "\"" : "null") + "," +
      "\"balance\":" + balance + "," +
      "\"equity\":" + equity + "," +
      "\"used_margin\":" + used_margin + "," +
      "\"free_margin\":" + free_margin + "," +
      "\"leverage\":" + leverage + "," +
      "\"server\":" + (actual_server != "" ? "\"" + JsonEscape(actual_server) + "\"" : "null") + "," +
      "\"platform\":\"MT5\"," +
      "\"instruments\":" + instruments + "," +
      "\"market_sessions\":" + market_sessions + "," +
      "\"instrument_errors\":{}," +
      "\"candle_batches\":" + candle_batches + "," +
      "\"positions\":" + positions_json + "," +
      "\"positions_truncated\":" + (positions_truncated ? "true" : "false") + "," +
      "\"deals\":" + deals_json + "," +
      "\"deal_history_truncated\":" + (deal_history_truncated ? "true" : "false") + "," +
      "\"audit_deals\":" + audit_deals_json + "," +
      "\"deal_history_audit_truncated\":" + (deal_history_audit_truncated ? "true" : "false") + "," +
      "\"deal_history_audit_lookback_hours\":" + IntegerToString(MathMax(1, DealHistoryLookbackHours)) +
      "}";
}

bool RefreshServerUtcOffset()
{
   datetime server_time = TimeTradeServer();
   datetime utc_time = TimeGMT();
   if(server_time <= 0 || utc_time <= 0)
      return false;

   long offset_seconds = (long)server_time - (long)utc_time;
   if(MathAbs((double)offset_seconds) > 14.0 * 3600.0)
      return false;

   g_server_utc_offset_seconds = offset_seconds;
   return true;
}

bool SendTerminalDiscovery()
{
   string broker = DetectBrokerCode();
   long login = AccountInfoInteger(ACCOUNT_LOGIN);
   string server = AccountInfoString(ACCOUNT_SERVER);
   if(broker == "" || login <= 0 || server == "" ||
      !TerminalInfoInteger(TERMINAL_CONNECTED))
      return false;

   long mode_value = AccountInfoInteger(ACCOUNT_TRADE_MODE);
   string account_mode = "UNKNOWN";
   if(mode_value == ACCOUNT_TRADE_MODE_DEMO) account_mode = "DEMO";
   else if(mode_value == ACCOUNT_TRADE_MODE_CONTEST) account_mode = "CONTEST";
   else if(mode_value == ACCOUNT_TRADE_MODE_REAL) account_mode = "REAL";

   string path = "/live-api/profiles/" + ProfileId + "/bridge/discovery";
   string body = "{\"broker\":\"" + JsonEscape(broker) + "\"," +
      "\"account_id\":\"" + IntegerToString(login) + "\"," +
      "\"terminal_id\":\"" + JsonEscape(KITT_TerminalInstanceId()) + "\"," +
      "\"server\":\"" + JsonEscape(server) + "\"," +
      "\"account_trade_mode\":\"" + account_mode + "\",\"platform\":\"MT5\"}";

   long timestamp = (long)TimeGMT();
   g_nonce_counter++;
   string nonce = IntegerToString(timestamp) + "-" +
      IntegerToString((long)GetTickCount64()) + "-" +
      IntegerToString(g_nonce_counter);
   string canonical = IntegerToString(timestamp) + "\n" + nonce +
      "\nPOST\n" + path + "\n" + body;
   string signature = "";
   if(!HmacSha256("", canonical, signature))
      return false;

   char request_body[];
   int copied = StringToCharArray(body, request_body, 0, WHOLE_ARRAY, CP_UTF8);
   if(copied <= 0) return false;
   ArrayResize(request_body, copied - 1);
   char response_body[];
   string response_headers;
   string headers = "Content-Type: application/json\r\n" +
      "X-KITT-Timestamp: " + IntegerToString(timestamp) + "\r\n" +
      "X-KITT-Nonce: " + nonce + "\r\n" +
      "X-KITT-Signature: " + signature + "\r\n";
   ResetLastError();
   int status = WebRequest("POST", g_api_url + path, headers,
      HttpTimeoutMilliseconds, request_body, response_body, response_headers);
   if(status < 200 || status >= 300)
   {
      string detail = CharArrayToString(response_body, 0, WHOLE_ARRAY, CP_UTF8);
      if(StringLen(detail) > 500) detail = StringSubstr(detail, 0, 500);
      PrintFormat("KITT bridge: terminal discovery failed; HTTP=%d error=%d; response=%s",
         status, GetLastError(), detail);
      return false;
   }

   string response = CharArrayToString(response_body, 0, WHOLE_ARRAY, CP_UTF8);
   string pairing_state = "";
   if(!JsonReadString(response, "state", pairing_state))
      return false;
   if(pairing_state == "PENDING")
   {
      Print("KITT bridge: MT5 discovery returned pending; telemetry remains paused until the server confirms automatic pairing.");
      return false;
   }
   if(pairing_state == "APPROVED")
      return true;
   Print("KITT bridge: discovery response did not confirm an approved pairing.");
   return false;
}

bool SendQuickQuoteTick()
{
   if(!TerminalInfoInteger(TERMINAL_CONNECTED) ||
      IntegerToString(AccountInfoInteger(ACCOUNT_LOGIN)) != ExpectedAccountLogin ||
      AccountInfoString(ACCOUNT_SERVER) != ExpectedServerName)
      return false;

   MqlTick tick;
   if(!SymbolInfoTick(XauUsdSymbol, tick) || tick.bid <= 0 ||
      tick.ask < tick.bid || tick.time_msc <= 0 ||
      tick.time_msc <= g_last_quote_tick_msc)
      return false;

   datetime m1_bar_time = iTime(XauUsdSymbol, PERIOD_M1, 0);
   double m1_open = iOpen(XauUsdSymbol, PERIOD_M1, 0);
   double m1_high = iHigh(XauUsdSymbol, PERIOD_M1, 0);
   double m1_low = iLow(XauUsdSymbol, PERIOD_M1, 0);
   double m1_close = iClose(XauUsdSymbol, PERIOD_M1, 0);
   if(m1_bar_time <= 0 ||
      !IsFinitePositive(m1_open) || !IsFinitePositive(m1_high) ||
      !IsFinitePositive(m1_low) || !IsFinitePositive(m1_close) ||
      m1_high < MathMax(MathMax(m1_open, m1_close), m1_low) ||
      m1_low > MathMin(m1_open, m1_close))
      return false;
   long m1_candle_time_msc = ((long)m1_bar_time - g_server_utc_offset_seconds) * 1000;
   if(m1_candle_time_msc <= 0 || m1_candle_time_msc > tick.time_msc ||
      tick.time_msc - m1_candle_time_msc > 62000)
      return false;

   string terminal_id = KITT_TerminalInstanceId();
   string account_id = IntegerToString(AccountInfoInteger(ACCOUNT_LOGIN));
   string server_name = AccountInfoString(ACCOUNT_SERVER);
   string payload = "{\"broker\":\"" + JsonEscape(DetectBrokerCode()) +
      "\",\"account_id\":\"" + JsonEscape(account_id) +
      "\",\"terminal_id\":\"" + JsonEscape(terminal_id) +
      "\",\"server_name\":\"" + JsonEscape(server_name) +
      "\",\"symbol\":\"XAUUSD\",\"broker_symbol\":\"" +
      JsonEscape(XauUsdSymbol) + "\",\"bid\":" + DoubleToString(tick.bid, 10) +
      ",\"ask\":" + DoubleToString(tick.ask, 10) +
      ",\"tick_time_msc\":" + IntegerToString(tick.time_msc) +
      ",\"m1_candle_time_msc\":" + IntegerToString(m1_candle_time_msc) +
      ",\"m1_open\":" + DoubleToString(m1_open, 10) +
      ",\"m1_high\":" + DoubleToString(m1_high, 10) +
      ",\"m1_low\":" + DoubleToString(m1_low, 10) +
      ",\"m1_close\":" + DoubleToString(m1_close, 10) + "}";

   long timestamp = (long)TimeGMT();
   g_nonce_counter++;
   string nonce = IntegerToString(timestamp) + "-" +
      IntegerToString((long)GetTickCount64()) + "-" + IntegerToString(g_nonce_counter);
   string canonical = IntegerToString(timestamp) + "\n" + nonce + "\nPOST\n" +
      g_quote_tick_path + "\n" + payload;
   string signature = "";
   if(!HmacSha256("", canonical, signature))
      return false;

   char request_body[];
   int copied = StringToCharArray(payload, request_body, 0, WHOLE_ARRAY, CP_UTF8);
   if(copied <= 0)
      return false;
   ArrayResize(request_body, copied - 1);
   char response_body[];
   string response_headers;
   string headers = "Content-Type: application/json\r\n" +
      "X-KITT-Timestamp: " + IntegerToString(timestamp) + "\r\n" +
      "X-KITT-Nonce: " + nonce + "\r\n" +
      "X-KITT-Signature: " + signature + "\r\n";
   ResetLastError();
   int timeout_ms = (int)MathMax(1000, MathMin(HttpTimeoutMilliseconds, 2000));
   int status = WebRequest("POST", g_api_url + g_quote_tick_path, headers,
      timeout_ms, request_body, response_body, response_headers);
   if(status < 200 || status >= 300)
   {
      PrintFormat("KITT quote tick rejected; HTTP=%d error=%d", status, GetLastError());
      return false;
   }
   g_last_quote_tick_msc = tick.time_msc;
   return true;
}


bool SendHeartbeat()
{
   if(!RefreshServerUtcOffset())
   {
      Print("KITT bridge: unable to determine broker-server UTC offset; telemetry not sent.");
      return false;
   }

   long timestamp = (long)TimeGMT();
   g_nonce_counter++;
   string nonce = IntegerToString(timestamp) + "-" +
                  IntegerToString((long)GetTickCount64()) + "-" +
                  IntegerToString(g_nonce_counter);

   // Establish and automatically pin the authenticated MT5 terminal identity before telemetry.
   // This does not grant order-execution permission.
   if(!SendTerminalDiscovery())
      return false;

   bool include_candles = (g_last_candle_sync == 0 ||
      (TimeLocal() - g_last_candle_sync) >= CandleSyncSeconds);
   string payload = BuildHeartbeatPayload(include_candles);

   string canonical = IntegerToString(timestamp) + "\n" + nonce + "\nPOST\n" +
                      g_endpoint_path + "\n" + payload;
   string signature = "";
   if(!HmacSha256("", canonical, signature))
   {
      Print("KITT bridge: HMAC-SHA256 signing failed; heartbeat not sent.");
      return false;
   }

   char request_body[];
   int copied = StringToCharArray(payload, request_body, 0, WHOLE_ARRAY, CP_UTF8);
   if(copied <= 0)
      return false;
   ArrayResize(request_body, copied - 1);

   char response_body[];
   string response_headers;
   string headers = "Content-Type: application/json\r\n" +
      "X-KITT-Timestamp: " + IntegerToString(timestamp) + "\r\n" +
      "X-KITT-Nonce: " + nonce + "\r\n" +
      "X-KITT-Signature: " + signature + "\r\n";

   ResetLastError();
   int status = WebRequest("POST", g_api_url + g_endpoint_path, headers,
                           HttpTimeoutMilliseconds, request_body,
                           response_body, response_headers);
   if(status < 200 || status >= 300)
   {
      string rejection_body = CharArrayToString(response_body, 0, WHOLE_ARRAY, CP_UTF8);
      if(StringLen(rejection_body) > 700)
         rejection_body = StringSubstr(rejection_body, 0, 700);
      PrintFormat("KITT bridge: heartbeat failed; HTTP=%d error=%d; response=%s",
                  status, GetLastError(), rejection_body);
      return false;
   }

   if(include_candles)
      g_last_candle_sync = TimeLocal();

   // Advance only after the server accepted and persisted this exact batch.
   // A crash before this point causes an idempotent replay on the next heartbeat.
   PersistCandleBackfillCursors();
   PersistDealHistoryCursor();
   // Audit progress is independent and advances only after this same accepted heartbeat.
   PersistDealHistoryAuditCursor();

   PrintFormat("KITT bridge: telemetry accepted; HTTP=%d; candles=%s",
               status, include_candles ? "included" : "not due");
   return true;
}

bool JsonReadString(const string json, const string key, string &value)
{
   string token = "\"" + key + "\"";
   int position = StringFind(json, token);
   if(position < 0)
      return false;
   position = StringFind(json, ":", position + StringLen(token));
   if(position < 0)
      return false;
   position++;
   while(position < StringLen(json) &&
         (StringGetCharacter(json, position) == ' ' ||
          StringGetCharacter(json, position) == '\t'))
      position++;
   if(position >= StringLen(json) || StringGetCharacter(json, position) != '"')
      return false;
   position++;
   value = "";
   bool escaped = false;
   for(int i = position; i < StringLen(json); i++)
   {
      ushort ch = StringGetCharacter(json, i);
      if(escaped)
      {
         if(ch == '"' || ch == '\\')
            value += ShortToString(ch);
         else if(ch == 'n')
            value += "\n";
         else if(ch == 'r')
            value += "\r";
         else if(ch == 't')
            value += "\t";
         else
            return false;
         escaped = false;
         continue;
      }
      if(ch == '\\')
      {
         escaped = true;
         continue;
      }
      if(ch == '"')
         return true;
      value += ShortToString(ch);
   }
   return false;
}

bool JsonReadNumber(const string json, const string key, double &value)
{
   string token = "\"" + key + "\"";
   int position = StringFind(json, token);
   if(position < 0)
      return false;
   position = StringFind(json, ":", position + StringLen(token));
   if(position < 0)
      return false;
   position++;
   while(position < StringLen(json) &&
         (StringGetCharacter(json, position) == ' ' ||
          StringGetCharacter(json, position) == '\t'))
      position++;
   int finish = position;
   while(finish < StringLen(json))
   {
      ushort ch = StringGetCharacter(json, finish);
      if(ch == ',' || ch == '}' || ch == ' ' || ch == '\r' || ch == '\n')
         break;
      finish++;
   }
   if(finish <= position)
      return false;
   value = StringToDouble(StringSubstr(json, position, finish - position));
   return MathIsValidNumber(value);
}

bool JsonReadBoolean(const string json, const string key, bool &value)
{
   string token = "\"" + key + "\"";
   int position = StringFind(json, token);
   if(position < 0)
      return false;
   position = StringFind(json, ":", position + StringLen(token));
   if(position < 0)
      return false;
   position++;
   while(position < StringLen(json) && StringGetCharacter(json, position) == ' ')
      position++;
   string raw = StringSubstr(json, position, 5);
   if(StringFind(raw, "true") == 0)
   {
      value = true;
      return true;
   }
   if(StringFind(raw, "false") == 0)
   {
      value = false;
      return true;
   }
   return false;
}

bool ExtractFirstSignal(const string response, string &signal_json)
{
   int array_start = StringFind(response, "\"signals\"");
   if(array_start < 0)
      return false;
   array_start = StringFind(response, "[", array_start);
   if(array_start < 0)
      return false;
   int start = array_start + 1;
   while(start < StringLen(response) &&
         (StringGetCharacter(response, start) == ' ' ||
          StringGetCharacter(response, start) == '\r' ||
          StringGetCharacter(response, start) == '\n'))
      start++;
   if(start >= StringLen(response) || StringGetCharacter(response, start) == ']')
   {
      signal_json = "";
      return true;
   }
   if(StringGetCharacter(response, start) != '{')
      return false;

   int depth = 0;
   bool in_string = false;
   bool escaped = false;
   for(int i = start; i < StringLen(response); i++)
   {
      ushort ch = StringGetCharacter(response, i);
      if(in_string)
      {
         if(escaped)
            escaped = false;
         else if(ch == '\\')
            escaped = true;
         else if(ch == '"')
            in_string = false;
         continue;
      }
      if(ch == '"')
         in_string = true;
      else if(ch == '{')
         depth++;
      else if(ch == '}')
      {
         depth--;
         if(depth == 0)
         {
            signal_json = StringSubstr(response, start, i - start + 1);
            return true;
         }
      }
   }
   return false;
}

bool SendSignalAcknowledgement(const string signal_id, const string outcome,
                               const string reason)
{
   string path = "/live-api/profiles/" + ProfileId + "/bridge/signals/ack";
   string terminal_id = KITT_TerminalInstanceId();
   if(terminal_id == "")
      return false;
   string payload = "{\"signal_id\":\"" + JsonEscape(signal_id) +
                    "\",\"terminal_id\":\"" + terminal_id +
                    "\",\"outcome\":\"" + outcome +
                    "\",\"reason\":\"" + JsonEscape(reason) + "\"}";
   long timestamp = (long)TimeGMT();
   g_nonce_counter++;
   string nonce = IntegerToString(timestamp) + "-" +
                  IntegerToString((long)GetTickCount64()) + "-" +
                  IntegerToString(g_nonce_counter);
   string canonical = IntegerToString(timestamp) + "\n" + nonce + "\nPOST\n" +
                      path + "\n" + payload;
   string signature = "";
   if(!HmacSha256("", canonical, signature))
      return false;

   char request_body[];
   int copied = StringToCharArray(payload, request_body, 0, WHOLE_ARRAY, CP_UTF8);
   if(copied <= 0)
      return false;
   ArrayResize(request_body, copied - 1);
   char response_body[];
   string response_headers;
   string headers = "Content-Type: application/json\r\n" +
      "X-KITT-Timestamp: " + IntegerToString(timestamp) + "\r\n" +
      "X-KITT-Nonce: " + nonce + "\r\n" +
      "X-KITT-Signature: " + signature + "\r\n";
   ResetLastError();
   int status = WebRequest("POST", g_api_url + path, headers,
                           HttpTimeoutMilliseconds, request_body,
                           response_body, response_headers);
   if(status < 200 || status >= 300)
   {
      PrintFormat("KITT bridge: signal acknowledgement failed; HTTP=%d error=%d",
                  status, GetLastError());
      return false;
   }
   string acknowledgement = CharArrayToString(response_body, 0, WHOLE_ARRAY, CP_UTF8);
   if(StringFind(acknowledgement, "\"status\":\"accepted\"") < 0 ||
      StringFind(acknowledgement, "\"signal_id\":\"" + signal_id + "\"") < 0)
   {
      Print("KITT bridge: acknowledgement was not confirmed by KITT; signal will be retried.");
      return false;
   }
   return true;
}

bool ValidateAndAcknowledgeSignal(const string signal_json)
{
   string signal_id = "";
   string broker = "";
   string account_id = "";
   string symbol = "";
   string direction = "";
   string expires_at = "";
   double entry = 0.0;
   double stop_loss = 0.0;
   bool risk_approved = false;

   if(!JsonReadString(signal_json, "signal_id", signal_id))
   {
      Print("KITT bridge: signal ID is missing or malformed; cannot acknowledge.");
      return false;
   }
   if(!JsonReadString(signal_json, "broker", broker) ||
      !JsonReadString(signal_json, "account_id", account_id) ||
      !JsonReadString(signal_json, "symbol", symbol) ||
      !JsonReadString(signal_json, "direction", direction) ||
      !JsonReadString(signal_json, "expires_at", expires_at) ||
      !JsonReadNumber(signal_json, "entry_price", entry) ||
      !JsonReadNumber(signal_json, "stop_loss", stop_loss) ||
      !JsonReadBoolean(signal_json, "risk_approved", risk_approved))
   {
      SendSignalAcknowledgement(signal_id, "REJECTED", "Signal is missing required or correctly typed fields.");
      Print("KITT bridge: signal failed required-field parsing and was rejected.");
      return false;
   }

   string rejection = "";
   if(broker != BrokerCode || account_id != ExpectedAccountLogin)
      rejection = "Signal account identity does not match this MT5 terminal.";
   else if(symbol != "EURUSD" && symbol != "XAUUSD")
      rejection = "Signal symbol is outside the KITT allowlist.";
   else if(direction != "BUY" && direction != "SELL")
      rejection = "Signal direction is invalid.";
   else if(!risk_approved)
      rejection = "Signal is not marked risk-approved by KITT.";
   else if(!IsFinitePositive(entry) || !IsFinitePositive(stop_loss))
      rejection = "Signal entry or stop-loss price is invalid.";
   else if((direction == "BUY" && stop_loss >= entry) ||
           (direction == "SELL" && stop_loss <= entry))
      rejection = "Signal stop-loss is on the wrong side of entry.";
   else
   {
      string expiry = StringSubstr(expires_at, 0, 10);
      StringReplace(expiry, "-", ".");
      string expiry_time = StringSubstr(expires_at, 11, 5);
      datetime expiry_utc = StringToTime(expiry + " " + expiry_time);
      if(expiry_utc <= 0 || TimeGMT() >= expiry_utc)
         rejection = "Signal is expired or has an invalid expiry timestamp.";
   }

   if(rejection != "")
   {
      if(signal_id != "")
         SendSignalAcknowledgement(signal_id, "REJECTED", rejection);
      Print("KITT bridge: signal rejected: ", rejection);
      return false;
   }

   if(!SendSignalAcknowledgement(signal_id, "RECEIVED", ""))
   {
      Print("KITT bridge: valid signal was not acknowledged; it will be retried.");
      return false;
   }

   Comment("KITT approved signal received (no trade submitted):\n",
           signal_json);
   Print("KITT bridge: approved signal validated and acknowledged. No order action taken.");
   return true;
}

bool SendSignalPoll()
{
   if(g_last_signal_poll > 0 &&
      (TimeLocal() - g_last_signal_poll) < SignalPollSeconds)
      return true;

   long timestamp = (long)TimeGMT();
   g_nonce_counter++;
   string nonce = IntegerToString(timestamp) + "-" +
                  IntegerToString((long)GetTickCount64()) + "-" +
                  IntegerToString(g_nonce_counter);
   string terminal_id = KITT_TerminalInstanceId();
   if(terminal_id == "")
      return false;
   string payload = "{\"limit\":1,\"terminal_id\":\"" + terminal_id + "\"}";
   string canonical = IntegerToString(timestamp) + "\n" + nonce + "\nPOST\n" +
                      g_signal_poll_path + "\n" + payload;
   string signature = "";
   if(!HmacSha256("", canonical, signature))
   {
      Print("KITT bridge: signal poll signing failed.");
      return false;
   }

   char request_body[];
   int copied = StringToCharArray(payload, request_body, 0, WHOLE_ARRAY, CP_UTF8);
   if(copied <= 0)
      return false;
   ArrayResize(request_body, copied - 1);

   char response_body[];
   string response_headers;
   string headers = "Content-Type: application/json\r\n" +
      "X-KITT-Timestamp: " + IntegerToString(timestamp) + "\r\n" +
      "X-KITT-Nonce: " + nonce + "\r\n" +
      "X-KITT-Signature: " + signature + "\r\n";

   ResetLastError();
   int status = WebRequest("POST", g_api_url + g_signal_poll_path, headers,
                           HttpTimeoutMilliseconds, request_body,
                           response_body, response_headers);
   if(status < 200 || status >= 300)
   {
      PrintFormat("KITT bridge: signal poll failed; HTTP=%d error=%d",
                  status, GetLastError());
      return false;
   }

   string response = CharArrayToString(response_body, 0, WHOLE_ARRAY, CP_UTF8);
   if(StringFind(response, "\"status\":\"success\"") < 0)
   {
      Print("KITT bridge: signal poll returned an unexpected response; not acknowledged.");
      return false;
   }

   string signal_json = "";
   if(!ExtractFirstSignal(response, signal_json))
   {
      Print("KITT bridge: malformed signal array; not acknowledged.");
      return false;
   }
   g_last_signal_poll = TimeLocal();
   if(signal_json == "")
   {
      Comment("KITT: no approved signals available. No trade submitted.");
      return true;
   }
   return ValidateAndAcknowledgeSignal(signal_json);
}

bool IsSafeApiBaseUrl(const string url)
{
   if(StringFind(url, "https://") == 0)
      return StringLen(url) > 8;

   string local_hosts[2] = {"http://127.0.0.1", "http://localhost"};
   for(int i = 0; i < 2; i++)
   {
      int prefix_length = StringLen(local_hosts[i]);
      if(StringFind(url, local_hosts[i]) != 0)
         continue;
      if(StringLen(url) == prefix_length)
         return true;
      ushort boundary = StringGetCharacter(url, prefix_length);
      if(boundary == ':' || boundary == '/')
         return true;
   }
   return false;
}

bool IsSafeProfileId(const string value)
{
   if(value == "")
      return false;
   for(int i = 0; i < StringLen(value); i++)
   {
      ushort c = StringGetCharacter(value, i);
      bool allowed = (c >= 'a' && c <= 'z') ||
                     (c >= 'A' && c <= 'Z') ||
                     (c >= '0' && c <= '9') ||
                     c == '_' || c == '-';
      if(!allowed)
         return false;
   }
   return true;
}

#include "KITT_DemoExecution.mqh"

int OnInit()
{
   if(!TerminalInfoInteger(TERMINAL_CONNECTED) || AccountInfoInteger(ACCOUNT_LOGIN)<=0 || DetectBrokerCode()=="")
   {
      Print("KITT bridge: connect a supported Headway or Exness MT5 account first.");
      return INIT_PARAMETERS_INCORRECT;
   }
   if(EurUsdSymbol == "" || XauUsdSymbol == "" || EurUsdSymbol == XauUsdSymbol)
   {
      Print("KITT bridge: configure two distinct broker symbols for EURUSD and XAUUSD.");
      return INIT_PARAMETERS_INCORRECT;
   }
   if(!IsSafeProfileId(ProfileId))
   {
      Print("KITT bridge: a safe profile ID is required.");
      return INIT_PARAMETERS_INCORRECT;
   }
   ExpectedAccountLogin=IntegerToString(AccountInfoInteger(ACCOUNT_LOGIN));
   ExpectedServerName=AccountInfoString(ACCOUNT_SERVER);
   BrokerCode=DetectBrokerCode();
   if(HeartbeatSeconds < 5 || HeartbeatSeconds > 300 ||
      SignalPollSeconds < 1 || SignalPollSeconds > 120 ||
      ExecutionPollSeconds < 1 || ExecutionPollSeconds > 120 ||
      MaxExecutionSlippagePoints < 0 || MaxExecutionSlippagePoints > 100 ||
      KittMagicNumber <= 0 ||
      CandleSyncSeconds < 30 || CandleSyncSeconds > 3600 ||
      HttpTimeoutMilliseconds < 1000 || HttpTimeoutMilliseconds > 60000 ||
      CandleHistoryBars < 30 || CandleHistoryBars > 500 ||
      DealHistoryLookbackHours < 1 || DealHistoryLookbackHours > 2160)
   {
      Print("KITT bridge: one or more timing/history inputs are invalid.");
      return INIT_PARAMETERS_INCORRECT;
   }
   if(!IsSafeApiBaseUrl(ApiBaseUrl) ||
      (StringFind(AgentBaseUrl,"http://127.0.0.1")!=0 && StringFind(AgentBaseUrl,"http://localhost")!=0))
   {
      Print("KITT bridge: API must use HTTPS remotely; local signer must use localhost.");
      return INIT_PARAMETERS_INCORRECT;
   }

   g_api_url = ApiBaseUrl;
   while(StringLen(g_api_url) > 0 &&
         StringSubstr(g_api_url, StringLen(g_api_url) - 1, 1) == "/")
      g_api_url = StringSubstr(g_api_url, 0, StringLen(g_api_url) - 1);

   g_endpoint_path = "/live-api/profiles/" + ProfileId + "/bridge/heartbeat";
   g_signal_poll_path = "/live-api/profiles/" + ProfileId + "/bridge/signals/poll";
   g_quote_tick_path = "/live-api/profiles/" + ProfileId + "/bridge/quote";
   // One-second scheduler keeps command/signal polling independent from telemetry cadence.
   EventSetTimer(1);
   PrintFormat("KITT MT5 connector initialized. Telemetry is active. Unified broker Quick entry=%s; REAL Long entry=%s. MT5 account mode is reported separately.", EnableBrokerOrderExecution ? "ON" : "OFF", EnableLiveLongExecution ? "ON" : "OFF");
   return INIT_SUCCEEDED;
}

void OnDeinit(const int reason)
{
   EventKillTimer();
}

void OnTimer()
{
   datetime now = TimeLocal();
   bool bridge_recent = (g_last_heartbeat_success > 0 &&
                         (now - g_last_heartbeat_success) <= 90);

   // Give position management and command acknowledgement priority. These
   // requests run before the slower account/deal heartbeat and quote update.
   if(bridge_recent)
      KITT_PollDemoExecution();

   if(bridge_recent)
      SendSignalPoll();

   bool heartbeat_due = (g_last_heartbeat_attempt == 0 ||
                         (now - g_last_heartbeat_attempt) >= HeartbeatSeconds);
   if(heartbeat_due)
   {
      g_last_heartbeat_attempt = now;
      if(SendHeartbeat())
         g_last_heartbeat_success = now;
   }

   // Signed XAUUSD quote updates are independent from full account telemetry.
   // At most one quote POST per second; execution polling remains first.
   if(g_last_heartbeat_success > 0 &&
      (now - g_last_heartbeat_success) <= 90 &&
      (g_last_quote_tick_attempt == 0 || (now - g_last_quote_tick_attempt) >= 1))
   {
      g_last_quote_tick_attempt = now;
      SendQuickQuoteTick();
   }
}

void OnTick()
{
   // Intentionally empty. This EA does not trade or react to price ticks.
}
//+------------------------------------------------------------------+
