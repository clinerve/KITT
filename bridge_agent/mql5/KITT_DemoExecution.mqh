// KITT MT5 execution transport. Included by KITT_Telemetry_Bridge.mq5.
// KITT Live supports DEMO and REAL accounts. The backend separately authorizes
// new entries per account and strategy; these EA switches are capability gates.
bool KITT_ExecutionAllowed()
{
   string server = AccountInfoString(ACCOUNT_SERVER);
   string actual_server = server;
   StringToLower(server);
   long mode = AccountInfoInteger(ACCOUNT_TRADE_MODE);
   bool demo_ok = mode == ACCOUNT_TRADE_MODE_DEMO &&
      EnableDemoOrderExecution &&
      (StringFind(server, "demo") >= 0 || StringFind(server, "trial") >= 0);
   bool real_ok = mode == ACCOUNT_TRADE_MODE_REAL &&
      (EnableLiveOrderExecution || EnableLiveLongExecution) &&
      StringFind(server, "demo") < 0 && StringFind(server, "trial") < 0;
   return (demo_ok || real_ok) &&
      TerminalInfoInteger(TERMINAL_CONNECTED) &&
      TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) &&
      MQLInfoInteger(MQL_TRADE_ALLOWED) &&
      AccountInfoInteger(ACCOUNT_TRADE_ALLOWED) &&
      AccountInfoInteger(ACCOUNT_TRADE_EXPERT) &&
      IntegerToString(AccountInfoInteger(ACCOUNT_LOGIN)) == ExpectedAccountLogin &&
      actual_server == ExpectedServerName &&
      actual_server != "";
}

bool KITT_DemoExecutionAllowed()
{
   return KITT_ExecutionAllowed();
}

bool KITT_PositionManagementAllowed()
{
   // Protective management is independent of new-entry permissions. This
   // keeps KITT-owned positions manageable after Quick/Long entry disarm.
   string server=AccountInfoString(ACCOUNT_SERVER);
   string actual_server=server;
   StringToLower(server);
   long mode=AccountInfoInteger(ACCOUNT_TRADE_MODE);
   bool demo_account=mode==ACCOUNT_TRADE_MODE_DEMO &&
      EnableDemoPositionManagement &&
      (StringFind(server,"demo")>=0 || StringFind(server,"trial")>=0);
   bool real_account=mode==ACCOUNT_TRADE_MODE_REAL &&
      EnableLivePositionManagement &&
      StringFind(server,"demo")<0 && StringFind(server,"trial")<0;
   bool account_identity=(IntegerToString(AccountInfoInteger(ACCOUNT_LOGIN))==ExpectedAccountLogin &&
      actual_server==ExpectedServerName && actual_server!="");
   bool terminal_ready=TerminalInfoInteger(TERMINAL_CONNECTED) &&
      TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) && MQLInfoInteger(MQL_TRADE_ALLOWED) &&
      AccountInfoInteger(ACCOUNT_TRADE_ALLOWED) && AccountInfoInteger(ACCOUNT_TRADE_EXPERT);
   return (demo_account || real_account) && account_identity && terminal_ready;
}

string KITT_TerminalInstanceId()
{
   uchar source[];
   uchar empty[];
   uchar digest[];
   if(!StringToUtf8Bytes(TerminalInfoString(TERMINAL_DATA_PATH),source)) return "";
   if(CryptEncode(CRYPT_HASH_SHA256,source,empty,digest)<=0) return "";
   return StringSubstr(HexEncode(digest),0,32);
}

bool KITT_SendExecutionAck(const string command_id, const string outcome,
                           const string ticket, const double price,
                           const double volume, const long retcode,
                           const string reason)
{
   string path = "/live-api/profiles/" + ProfileId + "/bridge/execution/ack";
   string terminal_id = KITT_TerminalInstanceId();
   if(terminal_id == "") return false;
   string payload = "{\"command_id\":\"" + JsonEscape(command_id) +
      "\",\"terminal_id\":\"" + terminal_id +
      "\",\"outcome\":\"" + outcome +
      "\",\"terminal_ticket\":\"" + JsonEscape(ticket) +
      "\",\"fill_price\":" + (IsFinitePositive(price) ? DoubleToString(price, 10) : "null") +
      ",\"filled_volume\":" + (IsFinitePositive(volume) ? DoubleToString(volume, 8) : "null") +
      ",\"retcode\":" + IntegerToString(retcode) +
      ",\"reason\":\"" + JsonEscape(reason) + "\"}";
   long timestamp = (long)TimeGMT();
   g_nonce_counter++;
   string nonce = IntegerToString(timestamp) + "-" +
      IntegerToString((long)GetTickCount64()) + "-" + IntegerToString(g_nonce_counter);
   string canonical = IntegerToString(timestamp) + "\n" + nonce + "\nPOST\n" + path + "\n" + payload;
   string signature = "";
   if(!HmacSha256("", canonical, signature))
      return false;
   char body[];
   int copied = StringToCharArray(payload, body, 0, WHOLE_ARRAY, CP_UTF8);
   if(copied <= 0) return false;
   ArrayResize(body, copied - 1);
   char response[];
   string response_headers;
   string headers = "Content-Type: application/json\r\n" +
      "X-KITT-Timestamp: " + IntegerToString(timestamp) + "\r\n" +
      "X-KITT-Nonce: " + nonce + "\r\n" +
      "X-KITT-Signature: " + signature + "\r\n";
   int status = WebRequest("POST", g_api_url + path, headers,
      HttpTimeoutMilliseconds, body, response, response_headers);
   if(status < 200 || status >= 300) return false;
   string answer = CharArrayToString(response, 0, WHOLE_ARRAY, CP_UTF8);
   return StringFind(answer, "\"status\":\"accepted\"") >= 0 &&
      StringFind(answer, "\"command_id\":\"" + command_id + "\"") >= 0;
}

bool KITT_BrokerOrderAlreadySeen(const string comment_tag)
{
   for(int i=0; i<PositionsTotal(); i++)
   {
      ulong ticket=PositionGetTicket(i);
      if(ticket>0 && PositionSelectByTicket(ticket) &&
         StringFind(PositionGetString(POSITION_COMMENT),comment_tag)>=0)
         return true;
   }
   for(int i=0; i<OrdersTotal(); i++)
   {
      ulong ticket=OrderGetTicket(i);
      if(ticket>0 && OrderSelect(ticket) &&
         StringFind(OrderGetString(ORDER_COMMENT),comment_tag)>=0)
         return true;
   }
   datetime to_time=TimeCurrent();
   if(to_time>0 && HistorySelect(to_time-90*86400,to_time))
   {
      for(int i=0; i<HistoryOrdersTotal(); i++)
      {
         ulong ticket=HistoryOrderGetTicket(i);
         if(ticket>0 && StringFind(HistoryOrderGetString(ticket,ORDER_COMMENT),comment_tag)>=0)
            return true;
      }
      for(int i=0; i<HistoryDealsTotal(); i++)
      {
         ulong ticket=HistoryDealGetTicket(i);
         if(ticket>0 && StringFind(HistoryDealGetString(ticket,DEAL_COMMENT),comment_tag)>=0)
            return true;
      }
   }
   return false;
}

bool KITT_ManageDemoPosition(const string json,const string action)
{
   string id="",broker="",account="",server="",symbol="",direction="",ticket_text="",position_identifier_text="",expiry="",position_comment="";
   double sl=0,tp=0,volume=0,position_magic=0;
   if(!JsonReadString(json,"command_id",id)||
      !JsonReadString(json,"broker",broker)||
      !JsonReadString(json,"account_id",account)||
      !JsonReadString(json,"server_name",server)||
      !JsonReadString(json,"symbol",symbol)||
      !JsonReadString(json,"direction",direction)||
      !JsonReadString(json,"position_ticket",ticket_text)||
      !JsonReadString(json,"position_identifier",position_identifier_text)||
      !JsonReadString(json,"expires_at",expiry)||
      !JsonReadString(json,"position_comment",position_comment)||
      !JsonReadNumber(json,"position_magic",position_magic)||
      !JsonReadNumber(json,"stop_loss",sl)||
      !JsonReadNumber(json,"take_profit",tp)||
      !JsonReadNumber(json,"volume",volume))
      return false;
   string expiry_date=StringSubstr(expiry,0,10);
   StringReplace(expiry_date,"-",".");
   datetime expires=StringToTime(expiry_date+" "+StringSubstr(expiry,11,5));
   // StringToTime parses the ISO UTC command expiry on the terminal's time basis.
   // Do not subtract the local/GMT offset: expiry comparisons below use TimeGMT().
   ulong requested_ticket=(ulong)StringToInteger(ticket_text);
   long position_identifier=(long)StringToInteger(position_identifier_text);
   ulong ticket=0;
   if(expires<=0||TimeGMT()>=expires)
   {
      KITT_SendExecutionAck(id,"REJECTED","",0,0,0,"Position-management command expired.");
      return false;
   }
   if(id==""||requested_ticket==0||IntegerToString((long)requested_ticket)!=ticket_text||
      position_identifier<=0||IntegerToString(position_identifier)!=position_identifier_text||
      !KITT_PositionManagementAllowed()||
      broker!=BrokerCode||account!=ExpectedAccountLogin||server!=ExpectedServerName||
      (symbol!="EURUSD"&&symbol!="XAUUSD")||
      (direction!="BUY"&&direction!="SELL")||
      !IsFinitePositive(position_magic)||position_magic>2147483647.0||
      MathFloor(position_magic)!=position_magic||
      !IsFinitePositive(sl)||!IsFinitePositive(tp)||!IsFinitePositive(volume))
   {
      KITT_SendExecutionAck(id,"REJECTED","",0,0,0,"Position-management identity or fields are invalid.");
      return false;
   }
   // Resolve the mutable ticket from MT5's stable POSITION_IDENTIFIER at
   // execution time. A broker ticket migration must not redirect management.
   for(int i=0;i<PositionsTotal();i++)
   {
      ulong candidate=PositionGetTicket(i);
      if(candidate==0||!PositionSelectByTicket(candidate))
         continue;
      if(PositionGetInteger(POSITION_IDENTIFIER)==position_identifier)
      {
         ticket=candidate;
         break;
      }
   }
   if(ticket==0||!PositionSelectByTicket(ticket)||
      PositionGetString(POSITION_SYMBOL)!=(symbol=="EURUSD"?EurUsdSymbol:XauUsdSymbol)||
      PositionGetInteger(POSITION_MAGIC)!=(long)position_magic||
      PositionGetString(POSITION_COMMENT)!=position_comment)
   {
      KITT_SendExecutionAck(id,"REJECTED","",0,0,0,"Stable position identifier is not an open position with the expected KITT ownership.");
      return false;
   }
   ticket_text=IntegerToString((long)ticket);
   string marker="KITT_MGMT_"+StringSubstr(id,0,24);
   if(GlobalVariableCheck(marker))
   {
      KITT_SendExecutionAck(id,"UNKNOWN",ticket_text,0,0,0,"Management marker exists; reconcile broker position before retry.");
      return false;
   }
   string broker_symbol=PositionGetString(POSITION_SYMBOL);
   double current_volume=PositionGetDouble(POSITION_VOLUME);
   double old_sl=PositionGetDouble(POSITION_SL);
   double old_tp=PositionGetDouble(POSITION_TP);
   long position_type=PositionGetInteger(POSITION_TYPE);
   if((direction=="BUY"&&position_type!=POSITION_TYPE_BUY)||
      (direction=="SELL"&&position_type!=POSITION_TYPE_SELL)||
      volume>current_volume+1e-9)
   {
      KITT_SendExecutionAck(id,"REJECTED","",0,0,0,"Position direction or requested volume no longer matches.");
      return false;
   }
   MqlTick tick;
   if(!SymbolInfoTick(broker_symbol,tick)||tick.time<=0||
      !IsFinitePositive(tick.bid)||!IsFinitePositive(tick.ask)||tick.ask<tick.bid||
      (long)TimeTradeServer()-(long)tick.time < -5||
      (long)TimeTradeServer()-(long)tick.time>15)
   {
      KITT_SendExecutionAck(id,"REJECTED","",0,0,0,"Fresh valid broker tick required for position management.");
      return false;
   }
   MqlTradeRequest request;
   MqlTradeCheckResult check;
   MqlTradeResult result;
   ZeroMemory(request);ZeroMemory(check);ZeroMemory(result);
   request.symbol=broker_symbol;
   request.position=ticket;
   request.magic=(ulong)position_magic;
   string owner_tag=position_comment;
   int owner_separator=StringFind(owner_tag,":");
   if(owner_separator>0) owner_tag=StringSubstr(owner_tag,0,owner_separator);
   request.comment=(action=="CLOSE"&&(StringFind(owner_tag,"KQ")==0||StringFind(owner_tag,"KL")==0)?
      owner_tag+":"+StringSubstr(id,0,12):"KITT-MGMT:"+StringSubstr(id,0,12));
   if(action=="MODIFY")
   {
      double point=SymbolInfoDouble(broker_symbol,SYMBOL_POINT);
      double tick_size=SymbolInfoDouble(broker_symbol,SYMBOL_TRADE_TICK_SIZE);
      long stops=0,digits=0;
      bool stops_ok=SymbolInfoInteger(broker_symbol,SYMBOL_TRADE_STOPS_LEVEL,stops);
      bool digits_ok=SymbolInfoInteger(broker_symbol,SYMBOL_DIGITS,digits);
      if(!IsFinitePositive(point)||!IsFinitePositive(tick_size)||
         !stops_ok||!digits_ok||stops<0||digits<0||digits>10)
      {
         KITT_SendExecutionAck(id,"REJECTED","",0,0,0,"Broker stop or price specifications are invalid.");
         return false;
      }
      double distance=stops*point;
      double new_sl=NormalizeDouble(MathRound(sl/tick_size)*tick_size,(int)digits);
      double new_tp=NormalizeDouble(MathRound(tp/tick_size)*tick_size,(int)digits);
      // A valid existing stop may only be tightened. If the broker stop
      // is missing or already on the wrong side of market, allow replacement
      // only with a fresh, correctly sided, broker-distance-valid stop.
      if((direction=="BUY"&&(new_sl>=tick.bid||tick.bid-new_sl<distance||
            (old_sl>0&&old_sl<tick.bid&&new_sl<=old_sl)||new_tp<=tick.ask))||
         (direction=="SELL"&&(new_sl<=tick.ask||new_sl-tick.ask<distance||
            (old_sl>tick.ask&&new_sl>=old_sl)||new_tp>=tick.bid))||
         (old_tp>0&&new_tp!=old_tp&&
            ((direction=="BUY"&&new_tp<old_tp)||(direction=="SELL"&&new_tp>old_tp))))
      {
         KITT_SendExecutionAck(id,"REJECTED","",0,0,0,"Stop modification would loosen protection or violate broker stop rules.");
         return false;
      }
      request.action=TRADE_ACTION_SLTP;
      request.sl=new_sl;
      request.tp=new_tp;
   }
   else if(action=="CLOSE")
   {
      double step=SymbolInfoDouble(broker_symbol,SYMBOL_VOLUME_STEP);
      double minimum=SymbolInfoDouble(broker_symbol,SYMBOL_VOLUME_MIN);
      double maximum=SymbolInfoDouble(broker_symbol,SYMBOL_VOLUME_MAX);
      // Validate the broker's volume divisor and bounds before normalizing.
      if(!IsFinitePositive(step)||!IsFinitePositive(minimum)||
         !IsFinitePositive(maximum)||minimum>maximum||step>maximum||
         volume>current_volume+1e-9)
      {
         KITT_SendExecutionAck(id,"REJECTED","",0,0,0,"Broker volume specifications or requested close volume are invalid.");
         return false;
      }
      double normalized=NormalizeDouble(MathFloor((volume+1e-10)/step)*step,8);
      if(normalized<minimum||normalized>maximum||
         MathAbs(normalized-volume)>step*0.01)
      {
         KITT_SendExecutionAck(id,"REJECTED","",0,0,0,"Close volume violates broker minimum, maximum or step.");
         return false;
      }
      request.action=TRADE_ACTION_DEAL;
      request.volume=normalized;
      request.type=(position_type==POSITION_TYPE_BUY?ORDER_TYPE_SELL:ORDER_TYPE_BUY);
      request.price=(request.type==ORDER_TYPE_BUY?tick.ask:tick.bid);
      request.deviation=(ulong)MaxExecutionSlippagePoints;
      long filling_mode=0;
      SymbolInfoInteger(broker_symbol,SYMBOL_FILLING_MODE,filling_mode);
      request.type_filling=((filling_mode&SYMBOL_FILLING_IOC)==SYMBOL_FILLING_IOC?
         ORDER_FILLING_IOC:ORDER_FILLING_FOK);
   }
   else return false;

   if(!OrderCheck(request,check)||check.retcode!=0)
   {
      KITT_SendExecutionAck(id,"REJECTED","",0,0,check.retcode,"Position-management OrderCheck failed: "+check.comment);
      return false;
   }
   datetime marker_written=GlobalVariableSet(marker,(double)TimeGMT());
   GlobalVariablesFlush();
   if(marker_written==0 || !GlobalVariableCheck(marker))
   {
      KITT_SendExecutionAck(id,"UNKNOWN",ticket_text,0,0,0,
      "Position-management write-ahead marker could not be persisted; no action was sent; reconcile before retry.");
      return false;
   }
   ResetLastError();
   bool sent=OrderSend(request,result);
   if(!sent)
   {
      KITT_SendExecutionAck(id,"UNKNOWN",ticket_text,result.price,result.volume,result.retcode,
         "Position-management outcome uncertain; broker reconciliation required.");
      return false;
   }
   if(action=="CLOSE" && result.retcode==TRADE_RETCODE_DONE_PARTIAL)
   {
      // A partial close does not satisfy the requested close volume. Keep the
      // command unresolved until deal history proves the full requested amount.
      KITT_SendExecutionAck(id,"UNKNOWN",ticket_text,result.price,result.volume,result.retcode,
         "Partial close confirmed; requested close volume is not yet proven complete; reconcile broker deals before retry.");
      return false;
   }
   if(result.retcode==TRADE_RETCODE_DONE||result.retcode==TRADE_RETCODE_DONE_PARTIAL)
   {
      KITT_SendExecutionAck(id,"EXECUTED",ticket_text,
         (action=="CLOSE"?result.price:tick.bid),
         (action=="CLOSE"?result.volume:current_volume),result.retcode,result.comment);
      return true;
   }
   // PLACED, timeout, cancellation and all other non-final/uncertain results
   // remain quarantined. Only complete broker evidence may resolve them.
   KITT_SendExecutionAck(id,"UNKNOWN",ticket_text,result.price,result.volume,result.retcode,
      "Non-final management response; reconcile before retry.");
   return false;
}

bool KITT_ExecuteDemoCommand(const string json)
{
   string command_type="";
   if(JsonReadString(json,"command_type",command_type)&&command_type!="OPEN")
      return KITT_ManageDemoPosition(json,command_type);
   string id="", broker="", account="", server="", symbol="", side="", expiry="", position_comment="", owner_strategy="", long_account_id="";
   double volume=0, entry=0, max_deviation=0, sl=0, tp=0, risk_cash=0, position_magic=0;
   if(!JsonReadString(json,"command_id",id) ||
      !JsonReadString(json,"owner_strategy",owner_strategy) ||
      !JsonReadString(json,"broker",broker) ||
      !JsonReadString(json,"account_id",account) ||
      !JsonReadString(json,"server_name",server) ||
      !JsonReadString(json,"symbol",symbol) ||
      !JsonReadString(json,"direction",side) ||
      !JsonReadString(json,"expires_at",expiry) ||
      !JsonReadNumber(json,"volume",volume) ||
      !JsonReadNumber(json,"entry_price",entry) ||
      !JsonReadNumber(json,"max_entry_deviation",max_deviation) ||
      !JsonReadNumber(json,"stop_loss",sl) ||
      !JsonReadNumber(json,"take_profit",tp) ||
      !JsonReadNumber(json,"risk_cash",risk_cash))
      return false;

   if(!JsonReadNumber(json,"position_magic",position_magic)) position_magic=(double)KittMagicNumber;
   if(!JsonReadString(json,"position_comment",position_comment))
      position_comment="KITT:"+StringSubstr(id,0,16);
   else if((StringFind(position_comment,"KQ")==0 || StringFind(position_comment,"KL")==0) &&
           StringFind(position_comment,":")<0)
      position_comment=position_comment+":"+StringSubstr(id,0,12);
   if(owner_strategy=="LONG")
   {
      if(!JsonReadString(json,"long_account_id",long_account_id) ||
         StringFind(long_account_id,"KL")!=0 ||
         StringFind(position_comment,long_account_id+":")!=0)
      {
         KITT_SendExecutionAck(id,"REJECTED","",0,0,0,"Long command ownership tag is invalid.");
         return false;
      }
   }
   else if(StringFind(position_comment,"KL")==0)
   {
      KITT_SendExecutionAck(id,"REJECTED","",0,0,0,"Quick command cannot use Long ownership tags.");
      return false;
   }
   bool strategy_switch_allowed = KITT_ExecutionAllowed() &&
      (owner_strategy == "LONG"
         ? (AccountInfoInteger(ACCOUNT_TRADE_MODE) != ACCOUNT_TRADE_MODE_REAL || EnableLiveLongExecution)
         : (AccountInfoInteger(ACCOUNT_TRADE_MODE) != ACCOUNT_TRADE_MODE_REAL || EnableLiveOrderExecution));
   if(!strategy_switch_allowed)
   {
      KITT_SendExecutionAck(id,"REJECTED","",0,0,0,"EA strategy switch or account-mode permission is disabled.");
      return false;
   }
   if((owner_strategy!="QUICK" && owner_strategy!="LONG") ||
      broker != BrokerCode || account != ExpectedAccountLogin || server != ExpectedServerName ||
      (symbol != "EURUSD" && symbol != "XAUUSD") || (side != "BUY" && side != "SELL") ||
      !IsFinitePositive(volume) || !IsFinitePositive(entry) ||
      !IsFinitePositive(max_deviation) || !IsFinitePositive(sl) || !IsFinitePositive(tp) ||
      !IsFinitePositive(risk_cash) || !IsFinitePositive(position_magic) ||
      position_magic>2147483647.0 || MathFloor(position_magic)!=position_magic ||
      position_comment=="" || StringLen(position_comment)>31)
   {
      KITT_SendExecutionAck(id,"REJECTED","",0,0,0,"Command identity or numeric validation failed.");
      return false;
   }

   string date_part = StringSubstr(expiry,0,10);
   StringReplace(date_part,"-",".");
   datetime expires = StringToTime(date_part+" "+StringSubstr(expiry,11,5));
   if(expires <= 0 || TimeGMT() >= expires)
   {
      KITT_SendExecutionAck(id,"REJECTED","",0,0,0,"Execution command expired.");
      return false;
   }

   string marker = "KITT_EXEC_" + StringSubstr(id,0,24);
   string comment_tag=position_comment;
   if(comment_tag=="") comment_tag="KITT:"+StringSubstr(id,0,16);
   if(GlobalVariableCheck(marker)||KITT_BrokerOrderAlreadySeen(comment_tag))
   {
      KITT_SendExecutionAck(id,"UNKNOWN","",0,0,0,"Prior terminal marker or broker order found; reconcile before retry.");
      return false;
   }

   string broker_symbol = (symbol=="EURUSD" ? EurUsdSymbol : XauUsdSymbol);
   // These failures happen before OrderSend and before the write-ahead marker.
   // Report a definitive preflight rejection so the backend can release the
   // reservation instead of quarantining a command that never reached a broker.
   if(!SymbolSelect(broker_symbol,true))
   {
      KITT_SendExecutionAck(id,"REJECTED","",0,0,0,"Broker symbol could not be selected; no order was submitted.");
      return false;
   }
   MqlTick tick;
   if(!SymbolInfoTick(broker_symbol,tick))
   {
      KITT_SendExecutionAck(id,"REJECTED","",0,0,0,"Broker tick is unavailable; no order was submitted.");
      return false;
   }
   double tick_size=SymbolInfoDouble(broker_symbol,SYMBOL_TRADE_TICK_SIZE);
   double point=SymbolInfoDouble(broker_symbol,SYMBOL_POINT);
   double tick_value_loss=SymbolInfoDouble(broker_symbol,SYMBOL_TRADE_TICK_VALUE_LOSS);
   double min_volume=SymbolInfoDouble(broker_symbol,SYMBOL_VOLUME_MIN);
   double max_volume=SymbolInfoDouble(broker_symbol,SYMBOL_VOLUME_MAX);
   double step=SymbolInfoDouble(broker_symbol,SYMBOL_VOLUME_STEP);
   long digits=0, trade_mode=0, stops=0, filling=0;
   SymbolInfoInteger(broker_symbol,SYMBOL_DIGITS,digits);
   SymbolInfoInteger(broker_symbol,SYMBOL_TRADE_MODE,trade_mode);
   SymbolInfoInteger(broker_symbol,SYMBOL_TRADE_STOPS_LEVEL,stops);
   SymbolInfoInteger(broker_symbol,SYMBOL_FILLING_MODE,filling);
   string reject="";
   long quote_age_seconds=(long)TimeTradeServer()-(long)tick.time;
   // Validate every divisor and broker volume bound before any normalization.
   // A malformed/temporarily unavailable symbol specification must reject cleanly,
   // never reach volume/price arithmetic with a zero step or tick size.
   if(!IsFinitePositive(tick.bid)||!IsFinitePositive(tick.ask)||tick.ask<tick.bid||
      !IsFinitePositive(tick_size)||!IsFinitePositive(point)||!IsFinitePositive(step)||
      !IsFinitePositive(tick_value_loss)||!IsFinitePositive(min_volume)||
      !IsFinitePositive(max_volume)||min_volume>max_volume||step>max_volume||
      digits<0||digits>10||stops<0||tick.time<=0||
      quote_age_seconds < -5 || quote_age_seconds > 15)
      reject="Broker quote is stale or symbol specifications are invalid.";

   double price=0,actual_volume=0,rounded_sl=0,rounded_tp=0,min_distance=0;
   if(reject=="")
   {
      price=(side=="BUY" ? tick.ask : tick.bid);
      actual_volume=NormalizeDouble(MathFloor((volume+1e-10)/step)*step,8);
      rounded_sl=NormalizeDouble(MathRound(sl/tick_size)*tick_size,(int)digits);
      rounded_tp=NormalizeDouble(MathRound(tp/tick_size)*tick_size,(int)digits);
      min_distance=stops*point;
   }
   if(reject=="")
   {
      if(trade_mode==SYMBOL_TRADE_MODE_DISABLED||trade_mode==SYMBOL_TRADE_MODE_CLOSEONLY||
         (trade_mode==SYMBOL_TRADE_MODE_LONGONLY&&side=="SELL")||
         (trade_mode==SYMBOL_TRADE_MODE_SHORTONLY&&side=="BUY"))
         reject="Broker symbol trading mode blocks this direction.";
      else if(MathAbs(price-entry)>max_deviation)
         reject="Price moved beyond the approved entry-deviation bound.";
      else if(actual_volume<min_volume||actual_volume>max_volume||
         MathAbs(actual_volume-volume)>step*0.51)
         reject="Order volume violates broker min/max/step.";
      else if((MathAbs(price-rounded_sl)/tick_size)*tick_value_loss*actual_volume>risk_cash*1.02)
         reject="Current broker tick-value risk exceeds the approved cash-risk ceiling.";
      else if((side=="BUY"&&(rounded_sl>=tick.bid||rounded_tp<=tick.ask||
         tick.bid-rounded_sl<min_distance||rounded_tp-tick.ask<min_distance))||
         (side=="SELL"&&(rounded_sl<=tick.ask||rounded_tp>=tick.bid||
         rounded_sl-tick.ask<min_distance||tick.bid-rounded_tp<min_distance)))
         reject="Stop-loss or take-profit violates current broker stop geometry.";
   }

   if(reject=="")
   {
      long margin_mode=AccountInfoInteger(ACCOUNT_MARGIN_MODE);
      if(margin_mode==ACCOUNT_MARGIN_MODE_RETAIL_NETTING ||
         margin_mode==ACCOUNT_MARGIN_MODE_EXCHANGE)
      {
         for(int position_index=0; position_index<PositionsTotal(); position_index++)
         {
            ulong existing_ticket=PositionGetTicket(position_index);
            if(existing_ticket>0 && PositionSelectByTicket(existing_ticket) &&
               PositionGetString(POSITION_SYMBOL)==broker_symbol)
            {
               reject="Netting account already has a position on this symbol; reconcile it before another entry.";
               break;
            }
         }
      }
   }
   if(reject!="")
   {
      KITT_SendExecutionAck(id,"REJECTED","",0,0,0,reject);
      return false;
   }

   ENUM_ORDER_TYPE type=(side=="BUY"?ORDER_TYPE_BUY:ORDER_TYPE_SELL);
   double margin=0;
   if(reject==""&&(!OrderCalcMargin(type,broker_symbol,actual_volume,price,margin)||
      !IsFinitePositive(margin)||margin>AccountInfoDouble(ACCOUNT_MARGIN_FREE)*0.50))
      reject="MT5 margin precheck failed or exceeds half of free margin.";
   if(reject!="")
   {
      KITT_SendExecutionAck(id,"REJECTED","",0,0,0,reject);
      return false;
   }

   MqlTradeRequest request;
   MqlTradeCheckResult check;
   MqlTradeResult result;
   ZeroMemory(request); ZeroMemory(check); ZeroMemory(result);
   request.action=TRADE_ACTION_DEAL;
   request.symbol=broker_symbol;
   request.volume=actual_volume;
   request.type=type;
   request.price=price;
   request.sl=rounded_sl;
   request.tp=rounded_tp;
   request.deviation=(ulong)MaxExecutionSlippagePoints;
   request.magic=(ulong)position_magic;
   request.comment=position_comment;
   request.type_time=ORDER_TIME_GTC;
   request.type_filling=((filling&SYMBOL_FILLING_IOC)==SYMBOL_FILLING_IOC?
      ORDER_FILLING_IOC:ORDER_FILLING_FOK);

   if(!OrderCheck(request,check)||check.retcode!=0)
   {
      KITT_SendExecutionAck(id,"REJECTED","",0,0,check.retcode,
         "OrderCheck rejected: "+check.comment);
      return false;
   }

   // Write-ahead marker prevents duplicate market orders after a lost HTTP reply or terminal restart.
   datetime marker_written=GlobalVariableSet(marker,(double)TimeGMT());
   GlobalVariablesFlush();
   if(marker_written==0 || !GlobalVariableCheck(marker))
   {
      KITT_SendExecutionAck(id,"UNKNOWN","",0,0,0,
      "Write-ahead marker could not be persisted; no order was sent; reconcile before retry.");
      return false;
   }
   ResetLastError();
   bool sent=OrderSend(request,result);
   if(!sent)
   {
      KITT_SendExecutionAck(id,"UNKNOWN","",0,0,result.retcode,
         "OrderSend outcome uncertain; broker reconciliation required. Error="+IntegerToString(GetLastError()));
      return false;
   }
   if(result.retcode==TRADE_RETCODE_DONE||result.retcode==TRADE_RETCODE_DONE_PARTIAL)
   {
      string ticket=IntegerToString((long)(result.deal>0?result.deal:result.order));
      if(!KITT_SendExecutionAck(id,"EXECUTED",ticket,result.price,result.volume,
         result.retcode,result.comment))
         Print("KITT: fill acknowledged unsuccessfully; write-ahead marker retained.");
      return true;
   }
   KITT_SendExecutionAck(id,"UNKNOWN","",result.price,result.volume,result.retcode,
      "Non-final broker response; reconcile before any retry.");
   return false;
}

bool KITT_PollDemoExecution()
{
   if(!KITT_ExecutionAllowed()&&!KITT_PositionManagementAllowed()) return true;
   if(g_last_execution_poll>0&&TimeLocal()-g_last_execution_poll<ExecutionPollSeconds)
      return true;
   string path="/live-api/profiles/"+ProfileId+"/bridge/execution/poll";
   string terminal_id=KITT_TerminalInstanceId();
   if(terminal_id=="") return false;
   string payload="{\"limit\":1,\"terminal_id\":\""+terminal_id+"\"}";
   long timestamp=(long)TimeGMT();
   g_nonce_counter++;
   string nonce=IntegerToString(timestamp)+"-"+IntegerToString((long)GetTickCount64())+"-"+IntegerToString(g_nonce_counter);
   string canonical=IntegerToString(timestamp)+"\n"+nonce+"\nPOST\n"+path+"\n"+payload;
   string signature="";
   if(!HmacSha256("",canonical,signature)) return false;
   char body[];
   int copied=StringToCharArray(payload,body,0,WHOLE_ARRAY,CP_UTF8);
   if(copied<=0) return false;
   ArrayResize(body,copied-1);
   char response[];
   string response_headers;
   string headers="Content-Type: application/json\r\n"+
      "X-KITT-Timestamp: "+IntegerToString(timestamp)+"\r\n"+
      "X-KITT-Nonce: "+nonce+"\r\n"+
      "X-KITT-Signature: "+signature+"\r\n";
   int status=WebRequest("POST",g_api_url+path,headers,HttpTimeoutMilliseconds,
      body,response,response_headers);
   if(status<200||status>=300) return false;
   string answer=CharArrayToString(response,0,WHOLE_ARRAY,CP_UTF8);
   if(StringFind(answer,"\"status\":\"success\"")<0) return false;
   string command_json="";
   string normalized=answer;
   StringReplace(normalized,"\"commands\"","\"signals\"");
   if(!ExtractFirstSignal(normalized,command_json)) return false;
   g_last_execution_poll=TimeLocal();
   if(command_json=="") return true;
   return KITT_ExecuteDemoCommand(command_json);
}
