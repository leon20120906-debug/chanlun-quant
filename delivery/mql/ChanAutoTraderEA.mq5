//+------------------------------------------------------------------+
//| ChanAutoTraderEA.mq5                                             |
//| Reads Chan EA signal JSON from MQL5\Files and manages orders.     |
//+------------------------------------------------------------------+
#property strict
#property description "Chan auto trading EA framework. Default mode is dry-run."

#include <Trade/Trade.mqh>

const bool OfficialBspMt5BridgeEnabled = false; // hard disconnect; no legacy BSP/EA file polling

input string SignalLevelToken        = "KL_TYPE_K_1M";
input string SignalFileName          = "{SYMBOL}_{SIGNAL_LEVEL}_ea_signal.json";
input bool   UseBspFlowFallback      = false;
input bool   AllowBspFlowFallbackLive = false;
input string BspFlowFileName         = "{SYMBOL}_{SIGNAL_LEVEL}_bsp_flow.json";
input int    PollSeconds             = 5;
input bool   AllowLiveTrading        = false;
input bool   ShowStatusPanel         = true;
input bool   RequireSignalSymbolMatch = true;
input int    AllowedAccountLogin     = 0;

input bool   UseRiskPercent          = true;
input double RiskPercent             = 0.50;
input double FixedLot                = 0.01;
input bool   UseMinimumLot           = true;
input double MaxMarginUsagePercent   = 15.00;
input int    MaxPositionsTotal       = 3;
input int    MaxPositionsPerSymbol   = 1;
input bool   CloseOppositePosition   = true;
input int    MagicNumber             = 260425;
input int    MaxSpreadPoints         = 50;
input int    SlippagePoints          = 30;
input int    MaxEntryDeviationPoints = 200;
input double MinQualityMultiplier    = 0.50;

input int    SignalExpireMinutes     = 30;
input int    AtrPeriod               = 14;
input double AtrStopMultiplier       = 1.50;
input double AtrBufferMultiplier     = 0.15;
input double SpreadBufferMultiplier  = 2.00;

input double Tp1R                    = 1.00;
input double Tp1ClosePercent         = 50.0;
input double Tp2R                    = 2.00;
input bool   UseBreakEven            = true;
input bool   UseTrailingStop         = true;
input double TrailingStartR          = 1.50;
input double TrailingDistanceR       = 1.00;

input string ExecutedSignalFileName  = "chan_ea_executed_signals.csv";

struct ChanEaSignal
{
   bool     valid;
   string   source;
   string   signal_id;
   string   symbol;
   string   side;
   string   action;
   string   setup_type;
   datetime anchor_dt;
   string   anchor_time_text;
   double   anchor_price;
   int      anchor_l0_segment_idx;
   double   entry_price;
   double   stop_loss;
   double   take_profit_1;
   double   take_profit_2;
   double   risk_price;
   double   quality_multiplier;
   int      expire_minutes;
   bool     internal_probe_ready;
   bool     internal_end_ready;
};

CTrade trade;
string g_lastFileSignature = "";
string g_lastReportedSignalId = "";
string g_lastStatus = "init";

// ---------- text / JSON helpers ----------
string Trim(string s)
{
   int start = 0;
   int end = StringLen(s) - 1;
   while(start <= end && StringGetCharacter(s, start) <= 32) start++;
   while(end >= start && StringGetCharacter(s, end) <= 32) end--;
   if(start > end) return "";
   return StringSubstr(s, start, end - start + 1);
}

string NormalizeJsonText(string text)
{
   string clean = "";
   for(int i = 0; i < StringLen(text); i++)
   {
      int ch = StringGetCharacter(text, i);
      if(ch >= 32)
         clean += StringSubstr(text, i, 1);
   }
   return clean;
}

string ToLowerText(string text)
{
   string copy = text;
   StringToLower(copy);
   return copy;
}

int SimpleTextChecksum(string text)
{
   int checksum = 0;
   for(int i = 0; i < StringLen(text); i++)
      checksum = (checksum * 131 + StringGetCharacter(text, i)) & 0x7fffffff;
   return checksum;
}

string SafeFileToken(string s)
{
   string text = Trim(s);
   string chars[] = {" ", "'", "/", "\\", ":", "."};
   for(int i = 0; i < ArraySize(chars); i++)
      StringReplace(text, chars[i], "_");
   return text;
}

string ResolveLevelToken()
{
   ENUM_TIMEFRAMES tf = (ENUM_TIMEFRAMES)Period();
   if(tf == PERIOD_M1)  return "KL_TYPE_K_1M";
   if(tf == PERIOD_M5)  return "KL_TYPE_K_5M";
   if(tf == PERIOD_M15) return "KL_TYPE_K_15M";
   if(tf == PERIOD_M30) return "KL_TYPE_K_30M";
   if(tf == PERIOD_H1)  return "KL_TYPE_K_60M";
   if(tf == PERIOD_H4)  return "KL_TYPE_K_4H";
   if(tf == PERIOD_D1)  return "KL_TYPE_K_DAY";
   return "KL_TYPE_K_1M";
}

string ResolveTemplateFileName(string templateText)
{
   string resolved = Trim(templateText);
   string signalLevel = Trim(SignalLevelToken);
   if(StringLen(signalLevel) == 0)
      signalLevel = "KL_TYPE_K_1M";
   StringReplace(resolved, "{SYMBOL}", SafeFileToken(_Symbol));
   StringReplace(resolved, "{SIGNAL_LEVEL}", signalLevel);
   StringReplace(resolved, "{LEVEL}", ResolveLevelToken());
   return resolved;
}

int FindMatchingJsonChar(string text, int openPos, int openChar, int closeChar)
{
   int depth = 0;
   bool inString = false;
   bool escaped = false;
   for(int i = openPos; i < StringLen(text); i++)
   {
      int ch = StringGetCharacter(text, i);
      if(inString)
      {
         if(escaped)
         {
            escaped = false;
            continue;
         }
         if(ch == 92)
         {
            escaped = true;
            continue;
         }
         if(ch == 34)
            inString = false;
         continue;
      }
      if(ch == 34)
      {
         inString = true;
         continue;
      }
      if(ch == openChar)
         depth++;
      if(ch == closeChar)
      {
         depth--;
         if(depth == 0)
            return i;
      }
   }
   return -1;
}

string GetJsonValue(string obj, string key)
{
   string keypat = "\"" + key + "\"";
   int kpos = StringFind(obj, keypat);
   if(kpos < 0) return "";
   int colon = StringFind(obj, ":", kpos + StringLen(keypat));
   if(colon < 0) return "";
   int i = colon + 1;
   while(i < StringLen(obj))
   {
      int ch = StringGetCharacter(obj, i);
      if(ch != 32 && ch != 9 && ch != 10 && ch != 13) break;
      i++;
   }
   if(i >= StringLen(obj)) return "";

   int ch = StringGetCharacter(obj, i);
   if(ch == 34)
   {
      bool escaped = false;
      for(int j = i + 1; j < StringLen(obj); j++)
      {
         int qch = StringGetCharacter(obj, j);
         if(escaped)
         {
            escaped = false;
            continue;
         }
         if(qch == 92)
         {
            escaped = true;
            continue;
         }
         if(qch == 34)
            return StringSubstr(obj, i + 1, j - (i + 1));
      }
      return "";
   }

   int comma = StringFind(obj, ",", i);
   int brace = StringFind(obj, "}", i);
   int bracket = StringFind(obj, "]", i);
   int endpos = StringLen(obj);
   if(comma >= 0 && comma < endpos) endpos = comma;
   if(brace >= 0 && brace < endpos) endpos = brace;
   if(bracket >= 0 && bracket < endpos) endpos = bracket;
   return Trim(StringSubstr(obj, i, endpos - i));
}

string ExtractJsonObjectByKey(string json, string key)
{
   string keypat = "\"" + key + "\"";
   int kpos = StringFind(json, keypat);
   if(kpos < 0) return "";
   int openPos = StringFind(json, "{", kpos + StringLen(keypat));
   if(openPos < 0) return "";
   int closePos = FindMatchingJsonChar(json, openPos, 123, 125);
   if(closePos < 0) return "";
   return StringSubstr(json, openPos + 1, closePos - openPos - 1);
}

string ExtractJsonArrayByKey(string json, string key)
{
   string keypat = "\"" + key + "\"";
   int kpos = StringFind(json, keypat);
   if(kpos < 0) return "";
   int openPos = StringFind(json, "[", kpos + StringLen(keypat));
   if(openPos < 0) return "";
   int closePos = FindMatchingJsonChar(json, openPos, 91, 93);
   if(closePos < 0) return "";
   return StringSubstr(json, openPos + 1, closePos - openPos - 1);
}

bool JsonBool(string obj, string key)
{
   string value = ToLowerText(Trim(GetJsonValue(obj, key)));
   return value == "true" || value == "1" || value == "yes";
}

double JsonDouble(string obj, string key, double defaultValue = 0.0)
{
   string value = Trim(GetJsonValue(obj, key));
   if(StringLen(value) == 0 || value == "null")
      return defaultValue;
   return StringToDouble(value);
}

int JsonInt(string obj, string key, int defaultValue = 0)
{
   string value = Trim(GetJsonValue(obj, key));
   if(StringLen(value) == 0 || value == "null")
      return defaultValue;
   return (int)StringToInteger(value);
}

bool ReadTextFile(string fileName, string &text)
{
   text = "";
   int handle = FileOpen(fileName, FILE_READ | FILE_TXT | FILE_ANSI | FILE_SHARE_READ | FILE_SHARE_WRITE);
   if(handle == INVALID_HANDLE)
      return false;
   while(!FileIsEnding(handle))
      text += FileReadString(handle);
   FileClose(handle);
   text = Trim(text);
   return StringLen(text) > 0;
}

// ---------- time / price helpers ----------
datetime ParseDateTime(string timeStr)
{
   timeStr = Trim(timeStr);
   timeStr = NormalizeJsonText(timeStr);
   StringReplace(timeStr, "T", " ");
   StringReplace(timeStr, "Z", "");
   StringReplace(timeStr, ".", "-");
   StringReplace(timeStr, "/", "-");

   string datePart = "";
   string timePart = "00:00:00";
   int spacePos = StringFind(timeStr, " ");
   if(spacePos >= 0)
   {
      datePart = StringSubstr(timeStr, 0, spacePos);
      timePart = StringSubstr(timeStr, spacePos + 1);
   }
   else
      datePart = timeStr;

   string timeParts[];
   int timePartsCount = StringSplit(timePart, ':', timeParts);
   if(timePartsCount == 2)
      timePart += ":00";

   string dateParts[];
   int datePartsCount = StringSplit(datePart, '-', dateParts);
   if(datePartsCount != 3)
      return 0;

   string normalized = dateParts[0] + "." + dateParts[1] + "." + dateParts[2] + " " + timePart;
   return StringToTime(normalized);
}

int CurrentSpreadPoints()
{
   double ask = SymbolInfoDouble(_Symbol, SYMBOL_ASK);
   double bid = SymbolInfoDouble(_Symbol, SYMBOL_BID);
   if(ask <= 0.0 || bid <= 0.0 || _Point <= 0.0)
      return 0;
   return (int)MathRound((ask - bid) / _Point);
}

double CurrentEntryPrice(string side)
{
   if(side == "buy")
      return SymbolInfoDouble(_Symbol, SYMBOL_ASK);
   if(side == "sell")
      return SymbolInfoDouble(_Symbol, SYMBOL_BID);
   return SymbolInfoDouble(_Symbol, SYMBOL_BID);
}

double GetAtrValue()
{
   int handle = iATR(_Symbol, PERIOD_CURRENT, MathMax(1, AtrPeriod));
   if(handle == INVALID_HANDLE)
      return 0.0;
   double buffer[];
   ArraySetAsSeries(buffer, true);
   int copied = CopyBuffer(handle, 0, 1, 1, buffer);
   IndicatorRelease(handle);
   if(copied <= 0)
      return 0.0;
   return buffer[0];
}

double NormalizePrice(double price)
{
   return NormalizeDouble(price, (int)SymbolInfoInteger(_Symbol, SYMBOL_DIGITS));
}

int VolumeDigitsByStep(double step)
{
   int digits = 0;
   double value = step;
   while(digits < 8 && MathAbs(value - MathRound(value)) > 0.00000001)
   {
      value *= 10.0;
      digits++;
   }
   return digits;
}

double NormalizeVolume(double volume)
{
   double minLot = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
   double maxLot = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MAX);
   double step = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP);
   if(step <= 0.0)
      step = 0.01;
   volume = MathMax(minLot, MathMin(maxLot, volume));
   volume = MathFloor(volume / step) * step;
   return NormalizeDouble(volume, VolumeDigitsByStep(step));
}

double MinimumTradableVolume()
{
   double minLot = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
   if(minLot <= 0.0)
      minLot = 0.01;
   return NormalizeVolume(minLot);
}

// ---------- signal parsing ----------
void ResetSignal(ChanEaSignal &signal)
{
   signal.valid = false;
   signal.source = "";
   signal.signal_id = "";
   signal.symbol = "";
   signal.side = "";
   signal.action = "";
   signal.setup_type = "";
   signal.anchor_dt = 0;
   signal.anchor_time_text = "";
   signal.anchor_price = 0.0;
   signal.anchor_l0_segment_idx = 0;
   signal.entry_price = 0.0;
   signal.stop_loss = 0.0;
   signal.take_profit_1 = 0.0;
   signal.take_profit_2 = 0.0;
   signal.risk_price = 0.0;
   signal.quality_multiplier = 1.0;
   signal.expire_minutes = SignalExpireMinutes;
   signal.internal_probe_ready = false;
   signal.internal_end_ready = false;
}

string BuildSignalId(ChanEaSignal &signal)
{
   string raw = signal.symbol + "_" + signal.side + "_" + signal.setup_type + "_seg" + IntegerToString(signal.anchor_l0_segment_idx) + "_" + signal.anchor_time_text;
   StringReplace(raw, " ", "_");
   StringReplace(raw, ":", "");
   StringReplace(raw, ".", "");
   StringReplace(raw, "-", "");
   return raw;
}

bool FillSignalFromObject(string obj, string source, ChanEaSignal &signal)
{
   ResetSignal(signal);
   signal.source = source;
   signal.symbol = GetJsonValue(obj, "symbol");
   if(StringLen(signal.symbol) == 0)
      signal.symbol = _Symbol;

   signal.side = ToLowerText(GetJsonValue(obj, "side"));
   if(StringLen(signal.side) == 0)
      signal.side = ToLowerText(GetJsonValue(obj, "event_side"));

   signal.action = ToLowerText(GetJsonValue(obj, "action"));
   if(StringLen(signal.action) == 0)
      signal.action = ToLowerText(GetJsonValue(obj, "entry_action"));

   signal.setup_type = GetJsonValue(obj, "setup_type");
   if(StringLen(signal.setup_type) == 0)
      signal.setup_type = GetJsonValue(obj, "event_type");

   signal.signal_id = GetJsonValue(obj, "signal_id");
   if(StringLen(signal.signal_id) == 0)
      signal.signal_id = GetJsonValue(obj, "id");

   signal.anchor_time_text = GetJsonValue(obj, "anchor_time");
   if(StringLen(signal.anchor_time_text) == 0)
      signal.anchor_time_text = GetJsonValue(obj, "confirmation_time");
   signal.anchor_dt = ParseDateTime(signal.anchor_time_text);
   signal.anchor_price = JsonDouble(obj, "anchor_price", JsonDouble(obj, "confirmation_price", 0.0));
   signal.anchor_l0_segment_idx = JsonInt(obj, "anchor_l0_segment_idx", JsonInt(obj, "anchor_segment_idx", 0));

   signal.entry_price = JsonDouble(obj, "entry_price", signal.anchor_price);
   signal.stop_loss = JsonDouble(obj, "stop_loss", 0.0);
   signal.take_profit_1 = JsonDouble(obj, "take_profit_1", 0.0);
   signal.take_profit_2 = JsonDouble(obj, "take_profit_2", 0.0);
   signal.risk_price = JsonDouble(obj, "risk_price", 0.0);
   signal.quality_multiplier = JsonDouble(obj, "quality_multiplier", 0.0);
   signal.expire_minutes = JsonInt(obj, "expire_minutes", SignalExpireMinutes);
   signal.internal_probe_ready = JsonBool(obj, "internal_probe_ready");
   signal.internal_end_ready = JsonBool(obj, "internal_end_ready");

   if(signal.quality_multiplier <= 0.0)
   {
      if(signal.internal_end_ready)
         signal.quality_multiplier = 1.0;
      else if(signal.internal_probe_ready)
         signal.quality_multiplier = 0.7;
      else
         signal.quality_multiplier = 0.5;
   }

   if(StringLen(signal.signal_id) == 0)
      signal.signal_id = BuildSignalId(signal);

   signal.valid = (
      (signal.side == "buy" || signal.side == "sell") &&
      StringLen(signal.action) > 0 &&
      signal.anchor_dt > 0 &&
      StringLen(signal.signal_id) > 0
   );
   return signal.valid;
}

bool ParseEaSignalJson(string json, ChanEaSignal &signal)
{
   string obj = ExtractJsonObjectByKey(json, "signal");
   if(StringLen(obj) == 0)
      obj = json;
   return FillSignalFromObject(obj, "ea_signal", signal);
}

bool FindLatestEnterEventInArray(string arrayInner, ChanEaSignal &bestSignal)
{
   bool found = false;
   int p = 0;
   while(true)
   {
      int openPos = StringFind(arrayInner, "{", p);
      if(openPos < 0)
         break;
      int closePos = FindMatchingJsonChar(arrayInner, openPos, 123, 125);
      if(closePos < 0)
         break;
      string obj = StringSubstr(arrayInner, openPos + 1, closePos - openPos - 1);
      p = closePos + 1;

      ChanEaSignal candidate;
      if(!FillSignalFromObject(obj, "bsp_flow", candidate))
         continue;
      if(candidate.action != "enter")
         continue;
      if(candidate.symbol != _Symbol && candidate.symbol != SafeFileToken(_Symbol))
         candidate.symbol = _Symbol;

      if(!found || candidate.anchor_dt > bestSignal.anchor_dt)
      {
         bestSignal = candidate;
         found = true;
      }
   }
   return found;
}

bool ParseBspFlowJson(string json, ChanEaSignal &signal)
{
   ResetSignal(signal);
   string status = GetJsonValue(json, "status");
   if(StringLen(status) > 0 && status != "ok")
      return false;

   bool found = false;
   string recentCases = ExtractJsonArrayByKey(json, "recent_cases");
   string cases = recentCases;
   if(StringLen(cases) == 0)
      cases = ExtractJsonArrayByKey(json, "cases");

   if(StringLen(cases) > 0)
   {
      int p = 0;
      while(true)
      {
         int openPos = StringFind(cases, "{", p);
         if(openPos < 0)
            break;
         int closePos = FindMatchingJsonChar(cases, openPos, 123, 125);
         if(closePos < 0)
            break;
         string caseObj = StringSubstr(cases, openPos + 1, closePos - openPos - 1);
         p = closePos + 1;

         string eventsInner = ExtractJsonArrayByKey(caseObj, "l0_event_analysis");
         ChanEaSignal caseBest;
         if(FindLatestEnterEventInArray(eventsInner, caseBest))
         {
            if(!found || caseBest.anchor_dt > signal.anchor_dt)
            {
               signal = caseBest;
               found = true;
            }
         }
      }
   }

   if(found)
      return true;

   string selectedCase = ExtractJsonObjectByKey(json, "selected_case");
   string eventsInner = ExtractJsonArrayByKey(selectedCase, "l0_event_analysis");
   return FindLatestEnterEventInArray(eventsInner, signal);
}

bool LoadLatestSignal(ChanEaSignal &signal, string &fileSignature, string &loadStatus)
{
   ResetSignal(signal);
   fileSignature = "";
   loadStatus = "";

   string eaFile = ResolveTemplateFileName(SignalFileName);
   string json = "";
   if(ReadTextFile(eaFile, json))
   {
      fileSignature = eaFile + "|" + IntegerToString(StringLen(json)) + "|" + IntegerToString(SimpleTextChecksum(json));
      if(ParseEaSignalJson(json, signal))
      {
         loadStatus = "signal loaded: " + eaFile;
         return true;
      }
      loadStatus = "ea signal file has no valid enter: " + eaFile;
   }
   else
      loadStatus = "ea signal file missing/unreadable: " + eaFile;

   if(!UseBspFlowFallback)
   {
      if(StringFind(loadStatus, "missing/unreadable") >= 0)
         loadStatus = loadStatus + "; bsp fallback disabled";
      else
         loadStatus = loadStatus + "; bsp fallback disabled";
      return false;
   }
   if(AllowLiveTrading && !AllowBspFlowFallbackLive)
   {
      loadStatus = loadStatus + "; bsp fallback disabled in live";
      return false;
   }

   string bspFile = ResolveTemplateFileName(BspFlowFileName);
   if(ReadTextFile(bspFile, json))
   {
      fileSignature = bspFile + "|" + IntegerToString(StringLen(json)) + "|" + IntegerToString(SimpleTextChecksum(json));
      if(ParseBspFlowJson(json, signal))
      {
         loadStatus = "fallback signal loaded: " + bspFile;
         return true;
      }
      loadStatus = loadStatus + "; bsp flow has no valid enter: " + bspFile;
   }
   else
      loadStatus = loadStatus + "; bsp flow missing/unreadable: " + bspFile;

   return false;
}

// ---------- risk / execution helpers ----------
bool IsSignalFresh(ChanEaSignal &signal)
{
   int minutes = signal.expire_minutes > 0 ? signal.expire_minutes : SignalExpireMinutes;
   return (TimeCurrent() - signal.anchor_dt) <= minutes * 60;
}

bool IsSignalSymbolMatch(ChanEaSignal &signal)
{
   if(!RequireSignalSymbolMatch)
      return true;
   return signal.symbol == _Symbol || signal.symbol == SafeFileToken(_Symbol);
}

bool IsAccountAllowed()
{
   if(AllowedAccountLogin <= 0)
      return true;
   return (int)AccountInfoInteger(ACCOUNT_LOGIN) == AllowedAccountLogin;
}

bool IsLiveTradingEnvironmentAllowed()
{
   if(!AllowLiveTrading)
      return true;
   if(!IsAccountAllowed())
   {
      g_lastStatus = "account blocked: " + IntegerToString((int)AccountInfoInteger(ACCOUNT_LOGIN));
      return false;
   }
   if(!TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) || !MQLInfoInteger(MQL_TRADE_ALLOWED))
   {
      g_lastStatus = "terminal/ea trading disabled";
      return false;
   }
   long tradeMode = SymbolInfoInteger(_Symbol, SYMBOL_TRADE_MODE);
   if(tradeMode == SYMBOL_TRADE_MODE_DISABLED)
   {
      g_lastStatus = "symbol trading disabled";
      return false;
   }
   return true;
}

bool IsEntryDeviationValid(ChanEaSignal &signal)
{
   if(MaxEntryDeviationPoints <= 0)
      return true;
   double currentEntry = CurrentEntryPrice(signal.side);
   if(currentEntry <= 0.0 || signal.entry_price <= 0.0 || _Point <= 0.0)
      return true;
   int deviation = (int)MathRound(MathAbs(currentEntry - signal.entry_price) / _Point);
   if(deviation > MaxEntryDeviationPoints)
   {
      g_lastStatus = "entry deviation blocked: " + IntegerToString(deviation);
      return false;
   }
   return true;
}

string SignalGlobalKey(string signalId)
{
   return "ChanEA_" + IntegerToString(SimpleTextChecksum(signalId));
}

bool WasSignalExecuted(string signalId)
{
   return GlobalVariableCheck(SignalGlobalKey(signalId));
}

void MarkSignalExecuted(string signalId)
{
   GlobalVariableSet(SignalGlobalKey(signalId), (double)TimeCurrent());
}

int CountAllEaPositions()
{
   int count = 0;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0 || !PositionSelectByTicket(ticket))
         continue;
      if((int)PositionGetInteger(POSITION_MAGIC) == MagicNumber)
         count++;
   }
   return count;
}

int CountSymbolEaPositions()
{
   int count = 0;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0 || !PositionSelectByTicket(ticket))
         continue;
      if(PositionGetString(POSITION_SYMBOL) != _Symbol)
         continue;
      if((int)PositionGetInteger(POSITION_MAGIC) == MagicNumber)
         count++;
   }
   return count;
}

bool HasSameSidePosition(string side)
{
   long wanted = side == "buy" ? POSITION_TYPE_BUY : POSITION_TYPE_SELL;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0 || !PositionSelectByTicket(ticket))
         continue;
      if(PositionGetString(POSITION_SYMBOL) != _Symbol)
         continue;
      if((int)PositionGetInteger(POSITION_MAGIC) != MagicNumber)
         continue;
      if(PositionGetInteger(POSITION_TYPE) == wanted)
         return true;
   }
   return false;
}

bool CloseOppositePositions(string side)
{
   long opposite = side == "buy" ? POSITION_TYPE_SELL : POSITION_TYPE_BUY;
   bool ok = true;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0 || !PositionSelectByTicket(ticket))
         continue;
      if(PositionGetString(POSITION_SYMBOL) != _Symbol)
         continue;
      if((int)PositionGetInteger(POSITION_MAGIC) != MagicNumber)
         continue;
      if(PositionGetInteger(POSITION_TYPE) != opposite)
         continue;
      if(AllowLiveTrading)
         ok = trade.PositionClose(ticket) && ok;
      else
         PrintFormat("[ChanEA][DRY] close opposite ticket=%I64u", ticket);
   }
   return ok;
}

void FillRiskPrices(ChanEaSignal &signal)
{
   double entry = CurrentEntryPrice(signal.side);
   if(signal.entry_price > 0.0)
      entry = signal.entry_price;
   signal.entry_price = NormalizePrice(entry);

   double atr = GetAtrValue();
   int spreadPoints = CurrentSpreadPoints();
   double spreadBuffer = spreadPoints * _Point * SpreadBufferMultiplier;
   double atrBuffer = atr * AtrBufferMultiplier;
   double buffer = MathMax(spreadBuffer, atrBuffer);

   if(signal.stop_loss <= 0.0)
   {
      double stopDistance = atr > 0.0 ? atr * AtrStopMultiplier : MathMax(100.0 * _Point, spreadBuffer * 2.0);
      if(signal.side == "buy")
         signal.stop_loss = signal.entry_price - stopDistance - buffer;
      else
         signal.stop_loss = signal.entry_price + stopDistance + buffer;
   }

   signal.stop_loss = NormalizePrice(signal.stop_loss);
   signal.risk_price = MathAbs(signal.entry_price - signal.stop_loss);

   if(signal.take_profit_1 <= 0.0 && signal.risk_price > 0.0)
   {
      if(signal.side == "buy")
         signal.take_profit_1 = signal.entry_price + signal.risk_price * Tp1R;
      else
         signal.take_profit_1 = signal.entry_price - signal.risk_price * Tp1R;
   }

   if(signal.take_profit_2 <= 0.0 && signal.risk_price > 0.0)
   {
      if(signal.side == "buy")
         signal.take_profit_2 = signal.entry_price + signal.risk_price * Tp2R;
      else
         signal.take_profit_2 = signal.entry_price - signal.risk_price * Tp2R;
   }

   signal.take_profit_1 = NormalizePrice(signal.take_profit_1);
   signal.take_profit_2 = NormalizePrice(signal.take_profit_2);
}

bool IsStopValid(ChanEaSignal &signal)
{
   if(signal.risk_price <= 0.0)
      return false;
   if(signal.side == "buy" && signal.stop_loss >= signal.entry_price)
      return false;
   if(signal.side == "sell" && signal.stop_loss <= signal.entry_price)
      return false;

   int stopLevel = (int)SymbolInfoInteger(_Symbol, SYMBOL_TRADE_STOPS_LEVEL);
   double minDistance = stopLevel * _Point;
   if(minDistance > 0.0 && signal.risk_price < minDistance)
      return false;
   return true;
}

double CalculateLot(ChanEaSignal &signal)
{
   if(UseMinimumLot)
      return MinimumTradableVolume();

   if(!UseRiskPercent)
      return NormalizeVolume(FixedLot);

   double tickSize = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   double tickValue = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_VALUE);
   if(tickSize <= 0.0 || tickValue <= 0.0 || signal.risk_price <= 0.0)
      return NormalizeVolume(FixedLot * signal.quality_multiplier);

   double equity = AccountInfoDouble(ACCOUNT_EQUITY);
   double riskMoney = equity * RiskPercent / 100.0 * signal.quality_multiplier;
   double lossPerLot = signal.risk_price / tickSize * tickValue;
   if(lossPerLot <= 0.0)
      return NormalizeVolume(FixedLot * signal.quality_multiplier);

   return NormalizeVolume(riskMoney / lossPerLot);
}

bool IsMarginLimitValid(ChanEaSignal &signal, double lot)
{
   if(MaxMarginUsagePercent <= 0.0)
      return true;
   if(lot <= 0.0)
   {
      g_lastStatus = "invalid lot";
      return false;
   }

   double equity = AccountInfoDouble(ACCOUNT_EQUITY);
   if(equity <= 0.0)
   {
      g_lastStatus = "invalid equity";
      return false;
   }

   ENUM_ORDER_TYPE orderType = signal.side == "buy" ? ORDER_TYPE_BUY : ORDER_TYPE_SELL;
   double price = CurrentEntryPrice(signal.side);
   if(price <= 0.0)
      price = signal.entry_price;
   if(price <= 0.0)
   {
      g_lastStatus = "invalid margin price";
      return false;
   }

   double newMargin = 0.0;
   if(!OrderCalcMargin(orderType, _Symbol, lot, price, newMargin))
   {
      g_lastStatus = "margin calc failed";
      PrintFormat("[ChanEA] margin calc failed err=%d symbol=%s lot=%.2f price=%.5f", GetLastError(), _Symbol, lot, price);
      return false;
   }

   double currentMargin = AccountInfoDouble(ACCOUNT_MARGIN);
   double maxMargin = equity * MaxMarginUsagePercent / 100.0;
   double projectedMargin = currentMargin + newMargin;
   if(projectedMargin > maxMargin)
   {
      g_lastStatus = "margin blocked: " + DoubleToString(projectedMargin, 2) + " > " + DoubleToString(maxMargin, 2);
      PrintFormat("[ChanEA] margin blocked current=%.2f new=%.2f projected=%.2f max=%.2f equity=%.2f",
         currentMargin,
         newMargin,
         projectedMargin,
         maxMargin,
         equity
      );
      return false;
   }
   return true;
}

void RecordExecution(ChanEaSignal &signal, ulong ticket, double lot)
{
   int handle = FileOpen(ExecutedSignalFileName, FILE_READ | FILE_WRITE | FILE_CSV | FILE_ANSI);
   if(handle == INVALID_HANDLE)
      return;
   FileSeek(handle, 0, SEEK_END);
   FileWrite(handle,
      signal.signal_id,
      _Symbol,
      signal.side,
      signal.anchor_time_text,
      DoubleToString(signal.entry_price, _Digits),
      DoubleToString(signal.stop_loss, _Digits),
      DoubleToString(signal.take_profit_1, _Digits),
      DoubleToString(signal.take_profit_2, _Digits),
      DoubleToString(lot, 2),
      IntegerToString(ticket),
      TimeToString(TimeCurrent(), TIME_DATE | TIME_SECONDS)
   );
   FileClose(handle);
}

bool CanSubmit(ChanEaSignal &signal)
{
   if(!IsLiveTradingEnvironmentAllowed())
      return false;
   if(!IsSignalSymbolMatch(signal))
   {
      g_lastStatus = "symbol mismatch: " + signal.symbol + " != " + _Symbol;
      return false;
   }
   if(signal.quality_multiplier < MinQualityMultiplier)
   {
      g_lastStatus = "quality blocked: " + DoubleToString(signal.quality_multiplier, 2);
      return false;
   }
   if(signal.action != "enter")
   {
      g_lastStatus = "signal action=" + signal.action;
      return false;
   }
   if(!IsSignalFresh(signal))
   {
      g_lastStatus = "signal expired: " + signal.anchor_time_text;
      return false;
   }
   if(WasSignalExecuted(signal.signal_id))
   {
      g_lastStatus = "already executed: " + signal.signal_id;
      return false;
   }
   int spread = CurrentSpreadPoints();
   if(MaxSpreadPoints > 0 && spread > MaxSpreadPoints)
   {
      g_lastStatus = "spread blocked: " + IntegerToString(spread);
      return false;
   }
   if(MaxPositionsTotal > 0 && CountAllEaPositions() >= MaxPositionsTotal && !CloseOppositePosition)
   {
      g_lastStatus = "max positions total reached";
      return false;
   }
   if(MaxPositionsPerSymbol > 0 && CountSymbolEaPositions() >= MaxPositionsPerSymbol && !CloseOppositePosition)
   {
      g_lastStatus = "max positions per symbol reached";
      return false;
   }
   if(HasSameSidePosition(signal.side))
   {
      g_lastStatus = "same side position exists";
      return false;
   }
   return true;
}

bool SubmitSignal(ChanEaSignal &signal)
{
   FillRiskPrices(signal);
   if(!IsEntryDeviationValid(signal))
      return false;
   if(!IsStopValid(signal))
   {
      g_lastStatus = "invalid stop/risk";
      return false;
   }

   double lot = CalculateLot(signal);
   if(!IsMarginLimitValid(signal, lot))
      return false;

   string comment = "ChanEA " + signal.signal_id;
   if(StringLen(comment) > 30)
      comment = StringSubstr(comment, 0, 30);

   PrintFormat("[ChanEA] signal=%s source=%s side=%s lot=%.2f entry=%.5f sl=%.5f tp1=%.5f tp2=%.5f live=%s",
      signal.signal_id,
      signal.source,
      signal.side,
      lot,
      signal.entry_price,
      signal.stop_loss,
      signal.take_profit_1,
      signal.take_profit_2,
      AllowLiveTrading ? "true" : "false"
   );

   if(!AllowLiveTrading)
   {
      g_lastReportedSignalId = signal.signal_id;
      g_lastStatus = "dry-run signal ready";
      return true;
   }

   if(CloseOppositePosition && !CloseOppositePositions(signal.side))
   {
      g_lastStatus = "close opposite failed";
      return false;
   }

   trade.SetExpertMagicNumber(MagicNumber);
   trade.SetDeviationInPoints(SlippagePoints);

   bool ok = false;
   if(signal.side == "buy")
      ok = trade.Buy(lot, _Symbol, 0.0, signal.stop_loss, signal.take_profit_2, comment);
   else
      ok = trade.Sell(lot, _Symbol, 0.0, signal.stop_loss, signal.take_profit_2, comment);

   if(ok)
   {
      ulong ticket = trade.ResultOrder();
      MarkSignalExecuted(signal.signal_id);
      RecordExecution(signal, ticket, lot);
      g_lastReportedSignalId = signal.signal_id;
      g_lastStatus = "order submitted ticket=" + IntegerToString(ticket);
      return true;
   }

   g_lastStatus = "order failed retcode=" + IntegerToString((int)trade.ResultRetcode());
   PrintFormat("[ChanEA] order failed retcode=%d desc=%s", trade.ResultRetcode(), trade.ResultRetcodeDescription());
   return false;
}

// ---------- position management ----------
string Tp1GlobalKey(ulong ticket)
{
   return "ChanEA_TP1_" + IntegerToString(ticket);
}

void ManageOpenPositions()
{
   trade.SetExpertMagicNumber(MagicNumber);
   trade.SetDeviationInPoints(SlippagePoints);

   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0 || !PositionSelectByTicket(ticket))
         continue;
      if(PositionGetString(POSITION_SYMBOL) != _Symbol)
         continue;
      if((int)PositionGetInteger(POSITION_MAGIC) != MagicNumber)
         continue;

      long type = PositionGetInteger(POSITION_TYPE);
      double openPrice = PositionGetDouble(POSITION_PRICE_OPEN);
      double sl = PositionGetDouble(POSITION_SL);
      double tp = PositionGetDouble(POSITION_TP);
      double volume = PositionGetDouble(POSITION_VOLUME);
      if(sl <= 0.0 || openPrice <= 0.0)
         continue;

      double risk = MathAbs(openPrice - sl);
      if(risk <= 0.0)
         continue;

      double bid = SymbolInfoDouble(_Symbol, SYMBOL_BID);
      double ask = SymbolInfoDouble(_Symbol, SYMBOL_ASK);
      double price = type == POSITION_TYPE_BUY ? bid : ask;
      double profitR = type == POSITION_TYPE_BUY ? (price - openPrice) / risk : (openPrice - price) / risk;

      string tp1Key = Tp1GlobalKey(ticket);
      if(profitR >= Tp1R && !GlobalVariableCheck(tp1Key))
      {
         double closeVolume = NormalizeVolume(volume * Tp1ClosePercent / 100.0);
         if(closeVolume > 0.0 && closeVolume < volume)
         {
            if(AllowLiveTrading)
               trade.PositionClosePartial(ticket, closeVolume);
            else
               PrintFormat("[ChanEA][DRY] partial close ticket=%I64u volume=%.2f", ticket, closeVolume);
         }

         if(UseBreakEven)
         {
            double newSl = NormalizePrice(openPrice);
            if(AllowLiveTrading)
               trade.PositionModify(ticket, newSl, tp);
            else
               PrintFormat("[ChanEA][DRY] move SL to BE ticket=%I64u sl=%.5f", ticket, newSl);
         }
         GlobalVariableSet(tp1Key, (double)TimeCurrent());
      }

      if(UseTrailingStop && profitR >= TrailingStartR)
      {
         double trailDistance = risk * TrailingDistanceR;
         double newSl = sl;
         if(type == POSITION_TYPE_BUY)
            newSl = NormalizePrice(price - trailDistance);
         else
            newSl = NormalizePrice(price + trailDistance);

         bool improves = (type == POSITION_TYPE_BUY && newSl > sl && newSl < price) ||
                         (type == POSITION_TYPE_SELL && newSl < sl && newSl > price);
         if(improves)
         {
            if(AllowLiveTrading)
               trade.PositionModify(ticket, newSl, tp);
            else
               PrintFormat("[ChanEA][DRY] trailing SL ticket=%I64u sl=%.5f", ticket, newSl);
         }
      }
   }
}

// ---------- panel / events ----------
void UpdateStatusPanel(ChanEaSignal &signal)
{
   if(!ShowStatusPanel)
   {
      Comment("");
      return;
   }

   string text = "ChanAutoTraderEA\n";
   text += "mode: " + (AllowLiveTrading ? "LIVE" : "DRY-RUN") + "\n";
   text += "status: " + g_lastStatus + "\n";
   text += "spread: " + IntegerToString(CurrentSpreadPoints()) + " points\n";
   text += "lot mode: " + (UseMinimumLot ? "MIN" : (UseRiskPercent ? "RISK%" : "FIXED")) + "\n";
   text += "margin/equity: " + DoubleToString(AccountInfoDouble(ACCOUNT_MARGIN), 2)
      + " / " + DoubleToString(AccountInfoDouble(ACCOUNT_EQUITY), 2)
      + " max " + DoubleToString(MaxMarginUsagePercent, 1) + "%\n";
   if(signal.valid)
   {
      text += "source: " + signal.source + "\n";
      text += "signal: " + signal.signal_id + "\n";
      text += "side/action: " + signal.side + " / " + signal.action + "\n";
      text += "anchor: " + signal.anchor_time_text + " @ " + DoubleToString(signal.anchor_price, _Digits) + "\n";
      text += "fresh: " + (IsSignalFresh(signal) ? "true" : "false") + "\n";
      text += "entry/sl/tp2: " + DoubleToString(signal.entry_price, _Digits) + " / "
         + DoubleToString(signal.stop_loss, _Digits) + " / "
         + DoubleToString(signal.take_profit_2, _Digits) + "\n";
      text += "quality: " + DoubleToString(signal.quality_multiplier, 2) + "\n";
   }
   Comment(text);
}

void ProcessSignalCycle()
{
   if(!OfficialBspMt5BridgeEnabled)
   {
      g_lastStatus = "official BSP MT5 bridge retired";
      UpdateStatusPanel();
      return;
   }
   ChanEaSignal signal;
   string signature = "";
   string loadStatus = "";
   bool loaded = LoadLatestSignal(signal, signature, loadStatus);
   if(!loaded)
   {
      ResetSignal(signal);
      g_lastStatus = loadStatus;
      UpdateStatusPanel(signal);
      return;
   }

   UpdateStatusPanel(signal);
   if(signature == g_lastFileSignature && signal.signal_id == g_lastReportedSignalId)
      return;
   g_lastFileSignature = signature;

   if(!CanSubmit(signal))
      return;

   SubmitSignal(signal);
}

int OnInit()
{
   trade.SetExpertMagicNumber(MagicNumber);
   trade.SetDeviationInPoints(SlippagePoints);
   EventSetTimer(MathMax(1, PollSeconds));
   g_lastStatus = "ready";
   PrintFormat("[ChanEA] initialized symbol=%s live=%s signal=%s fallback=%s",
      _Symbol,
      AllowLiveTrading ? "true" : "false",
      ResolveTemplateFileName(SignalFileName),
      ResolveTemplateFileName(BspFlowFileName)
   );
   return INIT_SUCCEEDED;
}

void OnDeinit(const int reason)
{
   EventKillTimer();
   Comment("");
   PrintFormat("[ChanEA] deinitialized reason=%d", reason);
}

void OnTimer()
{
   ManageOpenPositions();
   ProcessSignalCycle();
}

void OnTick()
{
   ManageOpenPositions();
}
