#property strict
#property version   "1.00"
#property description "Bridge sécurisée entre MT5 démo et le tableau de bord SMC."

#include <Trade/Trade.mqh>

input string InpApiBaseUrl = "";
input string InpTerminalToken = "";
input int InpPollSeconds = 10;

CTrade trade;
string g_api_base_url = "";
string g_pending_result = "";

int OnInit()
{
   if(StringFind(InpApiBaseUrl, "https://") != 0 || StringLen(InpTerminalToken) < 32)
   {
      Print("Configure l'URL Render et le jeton du terminal dans les paramètres de l'EA.");
      return INIT_PARAMETERS_INCORRECT;
   }

   if((ENUM_ACCOUNT_TRADE_MODE)AccountInfoInteger(ACCOUNT_TRADE_MODE) != ACCOUNT_TRADE_MODE_DEMO)
   {
      Print("Sécurité SMC : cet EA ne démarre que sur un compte MT5 de démonstration.");
      return INIT_FAILED;
   }

   g_api_base_url = InpApiBaseUrl;
   while(StringLen(g_api_base_url) > 0 &&
         StringSubstr(g_api_base_url, StringLen(g_api_base_url) - 1, 1) == "/")
      g_api_base_url = StringSubstr(g_api_base_url, 0, StringLen(g_api_base_url) - 1);

   trade.SetExpertMagicNumber(20361203);
   int timer_seconds = InpPollSeconds;
   if(timer_seconds < 5)
      timer_seconds = 5;
   EventSetTimer(timer_seconds);
   Print("SMC Demo Bridge démarré. Ajoute l'URL Render aux URL autorisées de MT5.");
   return INIT_SUCCEEDED;
}

void OnDeinit(const int reason)
{
   EventKillTimer();
}

void OnTick()
{
}

void OnTimer()
{
   if(!TerminalInfoInteger(TERMINAL_CONNECTED))
      return;

   if((ENUM_ACCOUNT_TRADE_MODE)AccountInfoInteger(ACCOUNT_TRADE_MODE) != ACCOUNT_TRADE_MODE_DEMO)
   {
      Print("Ordres bloqués : le compte MT5 n'est pas un compte démo.");
      return;
   }

   SendHeartbeat();
   if(StringLen(g_pending_result) > 0)
   {
      FlushPendingResult();
      return;
   }

   PollAndExecuteOneCommand();
}

string JsonEscape(string value)
{
   StringReplace(value, "\\", "\\\\");
   StringReplace(value, "\"", "\\\"");
   StringReplace(value, "\r", " ");
   StringReplace(value, "\n", " ");
   return value;
}

string NumberJson(const double value, const int digits = 8)
{
   return DoubleToString(value, digits);
}

string BuildPositionsJson()
{
   string json = "[";
   bool first = true;
   for(int index = 0; index < PositionsTotal(); index++)
   {
      ulong ticket = PositionGetTicket(index);
      if(ticket == 0 || !PositionSelectByTicket(ticket))
         continue;

      string side = PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY ? "BUY" : "SELL";
      if(!first)
         json += ",";
      first = false;
      json += StringFormat(
         "{\"ticket\":\"%I64u\",\"symbol\":\"%s\",\"side\":\"%s\",\"volume\":%s," +
         "\"open_price\":%s,\"current_price\":%s,\"profit\":%s,\"stop_loss\":%s,\"take_profit\":%s}",
         ticket,
         JsonEscape(PositionGetString(POSITION_SYMBOL)),
         side,
         NumberJson(PositionGetDouble(POSITION_VOLUME), 2),
         NumberJson(PositionGetDouble(POSITION_PRICE_OPEN)),
         NumberJson(PositionGetDouble(POSITION_PRICE_CURRENT)),
         NumberJson(PositionGetDouble(POSITION_PROFIT)),
         NumberJson(PositionGetDouble(POSITION_SL)),
         NumberJson(PositionGetDouble(POSITION_TP))
      );
   }
   return json + "]";
}

string BuildDealsJson()
{
   string json = "[";
   bool first = true;
   datetime end_time = TimeCurrent();
   datetime start_time = end_time - 90 * 24 * 60 * 60;
   if(!HistorySelect(start_time, end_time))
      return json + "]";

   int total = HistoryDealsTotal();
   int first_index = total > 100 ? total - 100 : 0;
   for(int index = first_index; index < total; index++)
   {
      ulong ticket = HistoryDealGetTicket(index);
      if(ticket == 0)
         continue;
      ENUM_DEAL_ENTRY entry = (ENUM_DEAL_ENTRY)HistoryDealGetInteger(ticket, DEAL_ENTRY);
      if(entry != DEAL_ENTRY_OUT && entry != DEAL_ENTRY_OUT_BY && entry != DEAL_ENTRY_INOUT)
         continue;

      ENUM_DEAL_TYPE deal_type = (ENUM_DEAL_TYPE)HistoryDealGetInteger(ticket, DEAL_TYPE);
      if(deal_type != DEAL_TYPE_BUY && deal_type != DEAL_TYPE_SELL)
         continue;

      string side = deal_type == DEAL_TYPE_BUY ? "BUY" : "SELL";
      if(!first)
         json += ",";
      first = false;
      json += StringFormat(
         "{\"ticket\":\"%I64u\",\"timestamp\":%I64d,\"symbol\":\"%s\",\"side\":\"%s\"," +
         "\"volume\":%s,\"profit\":%s,\"commission\":%s,\"swap\":%s}",
         ticket,
         HistoryDealGetInteger(ticket, DEAL_TIME),
         JsonEscape(HistoryDealGetString(ticket, DEAL_SYMBOL)),
         side,
         NumberJson(HistoryDealGetDouble(ticket, DEAL_VOLUME), 2),
         NumberJson(HistoryDealGetDouble(ticket, DEAL_PROFIT)),
         NumberJson(HistoryDealGetDouble(ticket, DEAL_COMMISSION)),
         NumberJson(HistoryDealGetDouble(ticket, DEAL_SWAP))
      );
   }
   return json + "]";
}

string BuildHeartbeatJson()
{
   return StringFormat(
      "{\"demo\":true,\"server\":\"%s\",\"currency\":\"%s\",\"balance\":%s,\"equity\":%s," +
      "\"free_margin\":%s,\"positions\":%s,\"deals\":%s}",
      JsonEscape(AccountInfoString(ACCOUNT_SERVER)),
      JsonEscape(AccountInfoString(ACCOUNT_CURRENCY)),
      NumberJson(AccountInfoDouble(ACCOUNT_BALANCE), 2),
      NumberJson(AccountInfoDouble(ACCOUNT_EQUITY), 2),
      NumberJson(AccountInfoDouble(ACCOUNT_MARGIN_FREE), 2),
      BuildPositionsJson(),
      BuildDealsJson()
   );
}

string RequestHeaders()
{
   return "Authorization: Bearer " + InpTerminalToken + "\r\n"
          + "Content-Type: application/json\r\n";
}

int SendRequest(const string method, const string path, const string body, string &response_text)
{
   char request_data[];
   int data_size = 0;
   if(StringLen(body) > 0)
   {
      data_size = StringToCharArray(body, request_data, 0, WHOLE_ARRAY, CP_UTF8);
      if(data_size > 0)
      {
         data_size--;
         ArrayResize(request_data, data_size);
      }
   }
   else
   {
      ArrayResize(request_data, 0);
   }

   char response_data[];
   string response_headers;
   ResetLastError();
   int status = WebRequest(
      method,
      g_api_base_url + path,
      RequestHeaders(),
      5000,
      request_data,
      response_data,
      response_headers
   );
   if(status == -1)
   {
      PrintFormat("Erreur WebRequest (%d). Vérifie les URL autorisées dans MT5.", GetLastError());
      return -1;
   }
   response_text = CharArrayToString(response_data, 0, -1, CP_UTF8);
   return status;
}

void SendHeartbeat()
{
   string response_text;
   int status = SendRequest("POST", "/api/terminal/heartbeat", BuildHeartbeatJson(), response_text);
   if(status != 200)
      PrintFormat("Heartbeat refusé (HTTP %d): %s", status, response_text);
}

void PollAndExecuteOneCommand()
{
   string response_text;
   int status = SendRequest("GET", "/api/terminal/poll", "", response_text);
   if(status != 200)
   {
      PrintFormat("Lecture de la file refusée (HTTP %d): %s", status, response_text);
      return;
   }
   if(response_text == "NO_COMMAND" || StringLen(response_text) == 0)
      return;

   string fields[];
   int count = StringSplit(response_text, StringGetCharacter("|", 0), fields);
   if(count != 6)
   {
      Print("Commande invalide reçue du serveur.");
      return;
   }
   ExecuteCommand(fields);
}

void ExecuteCommand(string &fields[])
{
   string command_id = fields[0];
   string side = fields[1];
   string symbol = fields[2];
   double volume = StringToDouble(fields[3]);
   int sl_points = (int)StringToInteger(fields[4]);
   int tp_points = (int)StringToInteger(fields[5]);
   bool success = false;
   ulong ticket = 0;
   double fill_price = 0;
   string message = "";

   if((ENUM_ACCOUNT_TRADE_MODE)AccountInfoInteger(ACCOUNT_TRADE_MODE) != ACCOUNT_TRADE_MODE_DEMO)
      message = "Compte non démo : ordre bloqué.";
   else if(!TerminalInfoInteger(TERMINAL_CONNECTED) || !MQLInfoInteger(MQL_TRADE_ALLOWED) ||
           !AccountInfoInteger(ACCOUNT_TRADE_ALLOWED))
      message = "Trading ou connexion MT5 non autorisé.";
   else if(side != "BUY" && side != "SELL")
      message = "Sens d'ordre invalide.";
   else if(volume <= 0 || volume > 0.10 || sl_points < 20 || tp_points < 20)
      message = "Volume ou niveaux de protection hors limites.";
   else if(!SymbolSelect(symbol, true))
      message = "Symbole indisponible dans MT5.";
   else
   {
      MqlTick tick;
      double point = SymbolInfoDouble(symbol, SYMBOL_POINT);
      int digits = (int)SymbolInfoInteger(symbol, SYMBOL_DIGITS);
      int stops_level = (int)SymbolInfoInteger(symbol, SYMBOL_TRADE_STOPS_LEVEL);
      double min_volume = SymbolInfoDouble(symbol, SYMBOL_VOLUME_MIN);
      double max_volume = SymbolInfoDouble(symbol, SYMBOL_VOLUME_MAX);
      double volume_step = SymbolInfoDouble(symbol, SYMBOL_VOLUME_STEP);

      bool valid_volume = volume >= min_volume && volume <= MathMin(max_volume, 0.10) &&
                          volume_step > 0 &&
                          MathAbs((volume - min_volume) / volume_step -
                                  MathRound((volume - min_volume) / volume_step)) < 0.000001;
      if(!valid_volume)
         message = "Volume incompatible avec les règles du symbole MT5.";
      else if(point <= 0 || !SymbolInfoTick(symbol, tick))
         message = "Prix indisponible pour ce symbole.";
      else if(sl_points <= stops_level || tp_points <= stops_level)
         message = "SL/TP trop proches selon les règles du broker.";
      else
      {
         double entry_price = side == "BUY" ? tick.ask : tick.bid;
         double stop_loss = side == "BUY"
                            ? NormalizeDouble(entry_price - sl_points * point, digits)
                            : NormalizeDouble(entry_price + sl_points * point, digits);
         double take_profit = side == "BUY"
                              ? NormalizeDouble(entry_price + tp_points * point, digits)
                              : NormalizeDouble(entry_price - tp_points * point, digits);
         trade.SetTypeFillingBySymbol(symbol);
         trade.SetDeviationInPoints(20);
         string comment = "SMC:" + StringSubstr(command_id, 0, 20);
         bool sent = side == "BUY"
                     ? trade.Buy(volume, symbol, 0, stop_loss, take_profit, comment)
                     : trade.Sell(volume, symbol, 0, stop_loss, take_profit, comment);
         uint retcode = trade.ResultRetcode();
         success = sent && (retcode == TRADE_RETCODE_DONE || retcode == TRADE_RETCODE_DONE_PARTIAL);
         ticket = trade.ResultOrder();
         fill_price = trade.ResultPrice();
         message = trade.ResultRetcodeDescription();
      }
   }

   g_pending_result = StringFormat(
      "{\"id\":\"%s\",\"success\":%s,\"ticket\":\"%I64u\",\"price\":%s,\"message\":\"%s\"}",
      JsonEscape(command_id),
      success ? "true" : "false",
      ticket,
      NumberJson(fill_price),
      JsonEscape(message)
   );
   FlushPendingResult();
}

void FlushPendingResult()
{
   if(StringLen(g_pending_result) == 0)
      return;
   string response_text;
   int status = SendRequest("POST", "/api/terminal/result", g_pending_result, response_text);
   if(status == 200)
      g_pending_result = "";
   else
      PrintFormat("Résultat en attente d'accusé serveur (HTTP %d): %s", status, response_text);
}
