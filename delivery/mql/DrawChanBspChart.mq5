//+------------------------------------------------------------------+
//| DrawChanBspChart.mq5                                             |
//| Shared L1 confirmed and near-confirmation markers.               |
//+------------------------------------------------------------------+
#property strict
#property indicator_chart_window
#property indicator_plots 0

#include "ChanMt5Common.mqh"

input string BspChartFile = "{SYMBOL}_KL_TYPE_K_1M_fractal_bsp.json";
input bool ShowCurrentTriggers = true;
input bool ShowWarnings = true;
input bool ShowPredictions = true;
input bool ShowLivePanel = true;
input bool AllowDisplayFixture = false;
input int RefreshSeconds = 1;
input color BuyColor = clrDeepSkyBlue;
input color SellColor = clrOrangeRed;
input color WarningColor = clrGold;
input color InvalidationColor = clrCrimson;
input int MarkerFontSize = 13;
input int LabelFontSize = 9;
input int LabelOffsetPoints = 120;
input bool ShowDashboard = true;

string g_prefix = "";
string g_signature = "";
struct BspBoardRow
{
   string symbol,signal,clock,detail;
   color ink;
   int rank;
};
struct BspFocus
{
   string symbol,signal,clock,detail,l2,l1,progress,source,code,side,stage;
   datetime point_time,signal_time;
   double point_price,limit;
   color ink;
};
int BspPanelFont(const int size)
{
   int dpi=(int)TerminalInfoInteger(TERMINAL_SCREEN_DPI);
   return (int)MathMax(6,MathRound(size*96.0/MathMax(96,dpi)));
}
#include "ChanBspFocus.mqh"
#include "ChanBspBoard.mqh"

const string BSP_DASH_FILE="ChanBspDashboard_M1.json";
bool g_usingBoard=false;
string g_boardSignature="";
BspBoardRow g_rows[];
BspFocus g_focus;
bool g_monitorAlive=false;
string g_connectionStatus="unavailable";

bool ReadBspUtf8(const string filename,string &json)
{
   json="";
   int h=FileOpen(filename,FILE_READ|FILE_BIN|FILE_SHARE_READ|FILE_SHARE_WRITE);
   if(h==INVALID_HANDLE) return false;
   ulong n=FileSize(h);
   uchar bytes[];
   uint got=0;
   if(n>0 && n<=1048576) got=FileReadArray(h,bytes,0,(int)n);
   FileClose(h);
   if(got==0 || got!=n) return false;
   json=CharArrayToString(bytes,0,(int)got,CP_UTF8);
   return StringLen(json)>0;
}

string UpperCopy(string value)
{
   StringToUpper(value);
   return value;
}

bool IsSupportedCode(string code)
{
   return code == "1B" || code == "1S" || code == "2B" || code == "2S"
      || code == "3B" || code == "3S" || code == "2B+3B" || code == "2S+3S";
}

bool IsLowerHexId(string value)
{
   if(StringLen(value) != 24) return false;
   for(int i = 0; i < StringLen(value); i++)
   {
      int ch = StringGetCharacter(value, i);
      if(!((ch >= 48 && ch <= 57) || (ch >= 97 && ch <= 102))) return false;
   }
   return true;
}

bool IsRowVisible(string row)
{
   string status = UpperCopy(ChanGetJsonValue(row, "status"));
   return status != "WITHDRAWN" && status != "EXPIRED" && status != "INVALIDATED";
}

bool SideMatchesCode(string side, string code)
{
   if(side == "buy") return StringSubstr(code, StringLen(code) - 1, 1) == "B";
   if(side == "sell") return StringSubstr(code, StringLen(code) - 1, 1) == "S";
   return false;
}

void DrawHudLabel(const string suffix, const int yDistance, const string text, const color clr)
{
   string name = g_prefix + suffix;
   if(!ObjectCreate(0, name, OBJ_LABEL, 0, 0, 0)) return;
   ObjectSetInteger(0, name, OBJPROP_CORNER, CORNER_LEFT_UPPER);
   ObjectSetInteger(0, name, OBJPROP_XDISTANCE, 12);
   ObjectSetInteger(0, name, OBJPROP_YDISTANCE, yDistance);
   ObjectSetInteger(0, name, OBJPROP_FONTSIZE, 10);
   ObjectSetInteger(0, name, OBJPROP_COLOR, clr);
   ObjectSetInteger(0, name, OBJPROP_SELECTABLE, false);
   ObjectSetInteger(0, name, OBJPROP_HIDDEN, true);
   ObjectSetInteger(0, name, OBJPROP_TIMEFRAMES, OBJ_ALL_PERIODS);
   ObjectSetString(0, name, OBJPROP_FONT, "KaiTi");
   ObjectSetString(0, name, OBJPROP_TEXT, text);
}

void DrawSnapshotStatus(const string status)
{
   DrawHudLabel("status", 30, status, clrLightGray);
}

string ExtractJsonObjectByKey(const string json, const string key)
{
   string needle = "\"" + key + "\"";
   int keyPos = StringFind(json, needle);
   if(keyPos < 0) return "";
   int openPos = StringFind(json, "{", keyPos + StringLen(needle));
   if(openPos < 0) return "";
   int closePos = ChanFindMatchingJsonChar(json, openPos, 123, 125);
   if(closePos < 0) return "";
   return StringSubstr(json, openPos + 1, closePos - openPos - 1);
}

void DrawLiveBspPanel(const string json)
{
   if(!ShowLivePanel) return;
   string panel = ExtractJsonObjectByKey(json, "live_bsp_panel");
   if(panel == "") return;

   string trendL2 = ChanGetJsonValue(panel, "trend_l2_cn");
   string trendL1 = ChanGetJsonValue(panel, "trend_l1_cn");
   string bspType = ChanGetJsonValue(panel, "bsp_type");
   string stageCn = ChanGetJsonValue(panel, "stage_cn");
   string nesting = ChanGetJsonValue(panel, "nesting_progress");
   string stepsBrief = ChanGetJsonValue(panel, "nesting_steps_brief");
   double invPrice = StringToDouble(ChanGetJsonValue(panel, "invalidation_price"));

   DrawHudLabel("hud_d1", 48, "维度1 走势：L2 " + trendL2 + " | L1 " + trendL1, clrSilver);
   string invText = invPrice > 0 ? (" | 失效线 " + DoubleToString(invPrice, _Digits)) : "";
   color stageClr = (StringFind(stageCn, "触发") >= 0) ? BuyColor : ((StringFind(stageCn, "预警") >= 0) ? WarningColor : clrSilver);
   DrawHudLabel("hud_d2", 66, "维度2 预期：" + bspType + "（" + stageCn + "）" + invText, stageClr);
   DrawHudLabel("hud_d3", 84, "维度3 区间套：" + nesting + " 绿灯 | " + stepsBrief, clrLightGray);

   if(invPrice > 0)
   {
      string lineName = g_prefix + "inv_line";
      if(ObjectCreate(0, lineName, OBJ_HLINE, 0, 0, invPrice))
      {
         ObjectSetInteger(0, lineName, OBJPROP_COLOR, InvalidationColor);
         ObjectSetInteger(0, lineName, OBJPROP_STYLE, STYLE_DASH);
         ObjectSetInteger(0, lineName, OBJPROP_WIDTH, 1);
         ObjectSetInteger(0, lineName, OBJPROP_SELECTABLE, false);
         ObjectSetInteger(0, lineName, OBJPROP_HIDDEN, true);
         ObjectSetInteger(0, lineName, OBJPROP_TIMEFRAMES, OBJ_ALL_PERIODS);
         ObjectSetString(0, lineName, OBJPROP_TOOLTIP, "当下买卖点硬失效线 @ " + DoubleToString(invPrice, _Digits));
      }
   }
}

bool DrawWarningRow(string row)
{
   if(!IsRowVisible(row)) return false;
   string id = ChanGetJsonValue(row, "event_id");
   string code = UpperCopy(ChanGetJsonValue(row, "bsp_code"));
   string displayCode = UpperCopy(ChanGetJsonValue(row, "display_code"));
   if(displayCode == "") displayCode = code;
   string side = ChanGetJsonValue(row, "side");
   string timeValue = ChanGetJsonValue(row, "signal_time");
   if(timeValue == "") timeValue = ChanGetJsonValue(row, "event_time");
   string priceValue = ChanGetJsonValue(row, "signal_price");
   if(priceValue == "") priceValue = ChanGetJsonValue(row, "event_price");
   datetime markerTime = ChanParseDateTime(timeValue);
   double markerPrice = StringToDouble(priceValue);
   string rowState = UpperCopy(ChanGetJsonValue(row, "state"));
   bool localPz = code == "L0_PZBC_B" || code == "L0_PZBC_S";
   bool pzWarning = localPz || code == "PZBC_B" || code == "PZBC_S";
   if(id == "" || ChanGetJsonValue(row, "target_level") != (localPz ? "L0" : "L1")
      || rowState != "WARNING" || ChanGetJsonValue(row, "formal_bsp") != "false"
      || (!IsSupportedCode(code) && !pzWarning) || !SideMatchesCode(side, code)
      || markerTime <= 0 || markerPrice <= 0)
      return false;

   if(pzWarning) displayCode = localPz ? "L0 盘背" : "L1 盘背";
   string base = g_prefix + "w_" + IntegerToString(ChanSimpleTextChecksum(id));
   string sideText = side == "buy" ? "买点" : "卖点";
   string reason = ChanGetJsonValue(row, "warning_reason");
   string tooltip = "背驰预警 " + displayCode
      + "\n" + TimeToString(markerTime, TIME_DATE | TIME_MINUTES)
      + " @ " + DoubleToString(markerPrice, _Digits)
      + (reason != "" ? ("\n" + reason) : "\n次级别背驰预警；可撤回；禁止自动交易");

   string markerName = base + "_m";
   if(!ObjectCreate(0, markerName, OBJ_TEXT, 0, markerTime, markerPrice)) return false;
   ObjectSetString(0, markerName, OBJPROP_TEXT, side == "buy" ? "△" : "▽");
   ObjectSetString(0, markerName, OBJPROP_FONT, "Times New Roman");
   ObjectSetInteger(0, markerName, OBJPROP_FONTSIZE, MathMax(8, MarkerFontSize));
   ObjectSetInteger(0, markerName, OBJPROP_ANCHOR, ANCHOR_CENTER);
   ObjectSetInteger(0, markerName, OBJPROP_BACK, false);
   SetCommonObjectProperties(markerName, WarningColor, tooltip);

   double direction = side == "buy" ? -1.0 : 1.0;
   double labelPrice = markerPrice + direction * MathMax(1, LabelOffsetPoints) * _Point;
   string labelName = base + "_t";
   if(ObjectCreate(0, labelName, OBJ_TEXT, 0, markerTime, labelPrice))
   {
      ObjectSetString(0, labelName, OBJPROP_TEXT, displayCode + " 预警" + sideText);
      ObjectSetString(0, labelName, OBJPROP_FONT, "KaiTi");
      ObjectSetInteger(0, labelName, OBJPROP_FONTSIZE, MathMax(8, LabelFontSize));
      ObjectSetInteger(0, labelName, OBJPROP_ANCHOR, side == "buy" ? ANCHOR_UPPER : ANCHOR_LOWER);
      SetCommonObjectProperties(labelName, WarningColor, tooltip);
   }
   return true;
}

int DrawWarningArray(string json, string key)
{
   string rows = ChanExtractJsonArrayByKey(json, key);
   int position = 0;
   int drawn = 0;
   while(true)
   {
      int begin = StringFind(rows, "{", position);
      if(begin < 0) break;
      int end = ChanFindMatchingJsonChar(rows, begin, 123, 125);
      if(end < 0) break;
      string row = StringSubstr(rows, begin + 1, end - begin - 1);
      position = end + 1;
      if(DrawWarningRow(row)) drawn++;
   }
   return drawn;
}

void ClearDisplay()
{
   if(g_signature == "__cleared__") return;
   ObjectsDeleteAll(0, g_prefix);
   g_signature = "__cleared__";
   DrawSnapshotStatus("一分钟买卖点数据未就绪");
   ChartRedraw(0);
}

void SetCommonObjectProperties(string name, color markerColor, string tooltip)
{
   ObjectSetInteger(0, name, OBJPROP_COLOR, markerColor);
   ObjectSetInteger(0, name, OBJPROP_SELECTABLE, false);
   ObjectSetInteger(0, name, OBJPROP_SELECTED, false);
   ObjectSetInteger(0, name, OBJPROP_HIDDEN, true);
   ObjectSetInteger(0, name, OBJPROP_TIMEFRAMES, OBJ_ALL_PERIODS);
   ObjectSetString(0, name, OBJPROP_TOOLTIP, tooltip);
}

bool DrawRow(string row, bool prediction)
{
   if(!IsRowVisible(row)) return false;

   string id = ChanGetJsonValue(row, "event_id");
   string code = UpperCopy(ChanGetJsonValue(row, "bsp_code"));
   string side = ChanGetJsonValue(row, "side");
   string timeValue = prediction ? ChanGetJsonValue(row, "event_time") : ChanGetJsonValue(row, "signal_time");
   string priceValue = prediction ? ChanGetJsonValue(row, "event_price") : ChanGetJsonValue(row, "signal_price");
   datetime markerTime = ChanParseDateTime(timeValue);
   double markerPrice = StringToDouble(priceValue);
   string rowState = UpperCopy(ChanGetJsonValue(row, "state"));
   if(id == "" || ChanGetJsonValue(row, "target_level") != "L1"
      || (prediction && (rowState != "NEAR" || ChanGetJsonValue(row, "formal_bsp") != "false"))
      || (!prediction && (rowState != "TRIGGERED" || ChanGetJsonValue(row, "formal_bsp") != "true"))
      || !IsSupportedCode(code) || !SideMatchesCode(side, code)
      || markerTime <= 0 || markerPrice <= 0)
      return false;

   string lane = prediction ? "p_" : "h_";
   string base = g_prefix + lane + IntegerToString(ChanSimpleTextChecksum(id));
   color markerColor = side == "buy" ? BuyColor : SellColor;
   string kindText = prediction ? "接近确认" : "正式";
   string sideText = side == "buy" ? "买点" : "卖点";
   string tooltip = kindText + sideText + " " + code
      + "\n" + TimeToString(markerTime, TIME_DATE | TIME_MINUTES)
      + " @ " + DoubleToString(markerPrice, _Digits)
      + (prediction ? "\n尚缺确认；候选可撤回；禁止交易"
         : "\nL1逐层确认；禁止自动交易");

   string markerName = base + "_m";
   if(!ObjectCreate(0, markerName, OBJ_TEXT, 0, markerTime, markerPrice)) return false;
   ObjectSetString(0, markerName, OBJPROP_TEXT, prediction ? "◇" : "●");
   ObjectSetString(0, markerName, OBJPROP_FONT, "Times New Roman");
   ObjectSetInteger(0, markerName, OBJPROP_FONTSIZE, MathMax(8, MarkerFontSize));
   ObjectSetInteger(0, markerName, OBJPROP_ANCHOR, ANCHOR_CENTER);
   ObjectSetInteger(0, markerName, OBJPROP_BACK, false);
   SetCommonObjectProperties(markerName, markerColor, tooltip);

   double direction = side == "buy" ? -1.0 : 1.0;
   double labelPrice = markerPrice + direction * MathMax(1, LabelOffsetPoints) * _Point;
   string codeName = base + "_c";
   if(ObjectCreate(0, codeName, OBJ_TEXT, 0, markerTime, labelPrice))
   {
      ObjectSetString(0, codeName, OBJPROP_TEXT, code + " ");
      ObjectSetString(0, codeName, OBJPROP_FONT, "Times New Roman");
      ObjectSetInteger(0, codeName, OBJPROP_FONTSIZE, MathMax(8, LabelFontSize));
      ObjectSetInteger(0, codeName, OBJPROP_ANCHOR, side == "buy" ? ANCHOR_RIGHT_UPPER : ANCHOR_RIGHT_LOWER);
      SetCommonObjectProperties(codeName, markerColor, tooltip);
   }

   string textName = base + "_t";
   if(ObjectCreate(0, textName, OBJ_TEXT, 0, markerTime, labelPrice))
   {
      ObjectSetString(0, textName, OBJPROP_TEXT, " " + kindText + sideText);
      ObjectSetString(0, textName, OBJPROP_FONT, "KaiTi");
      ObjectSetInteger(0, textName, OBJPROP_FONTSIZE, MathMax(8, LabelFontSize));
      ObjectSetInteger(0, textName, OBJPROP_ANCHOR, side == "buy" ? ANCHOR_LEFT_UPPER : ANCHOR_LEFT_LOWER);
      SetCommonObjectProperties(textName, markerColor, tooltip);
   }
   return true;
}

int DrawArray(string json, string key, bool prediction)
{
   string rows = ChanExtractJsonArrayByKey(json, key);
   int position = 0;
   int drawn = 0;
   while(true)
   {
      int begin = StringFind(rows, "{", position);
      if(begin < 0) break;
      int end = ChanFindMatchingJsonChar(rows, begin, 123, 125);
      if(end < 0) break;
      string row = StringSubstr(rows, begin + 1, end - begin - 1);
      position = end + 1;
      if(DrawRow(row, prediction)) drawn++;
   }
   return drawn;
}

bool IsValidGeneration(string json, string &revision)
{
   if(ChanGetJsonValue(json, "schema_version") != "sidepath_mt5_generation_v1") return false;
   if(ChanGetJsonValue(json, "symbol") != _Symbol) return false;
   if(ChanGetJsonValue(json, "base_level") != "1M") return false;
   revision = ChanGetJsonValue(json, "revision");
   return StringFind(revision, "sha256:") == 0 && StringLen(revision) == 71;
}

bool IsValidPayload(string json, string generationRevision)
{
   if(ChanGetJsonValue(json, "schema_version") != "mt5_fractal_bsp_v1") return false;
   if(ChanGetJsonValue(json, "symbol") != _Symbol) return false;
   if(ChanGetJsonValue(json, "base_level") != "1M") return false;
   if(ChanGetJsonValue(json, "target_level") != "L1") return false;
   if(ChanGetJsonValue(json, "analysis_path") != "v70_right_edge_live_bsp") return false;
   string status = ChanGetJsonValue(json, "status");
   if(status != "ok" && status != "unavailable") return false;
   if(ChanGetJsonValue(json, "execution_allowed") != "false") return false;
   if(ChanGetJsonValue(json, "source_generation_revision") != generationRevision) return false;
   string revision = ChanGetJsonValue(json, "revision");
   if(StringFind(revision, "sha256:") != 0) return false;
   if(StringFind(json, "\"markers\"") < 0 || StringFind(json, "\"near_markers\"") < 0) return false;
   return true;
}

void RefreshStandalone()
{
   string filename = ChanResolveTemplateFileName(BspChartFile);
   // Existing saved charts may still hold the retired standalone filename.
   if(StringFind(filename, "_bsp_chart.json") >= 0)
      StringReplace(filename, "_bsp_chart.json", "_fractal_bsp.json");
   string generationFile = filename;
   if(StringFind(generationFile, "_fractal_bsp.json") < 0)
   {
      ClearDisplay();
      return;
   }
   StringReplace(generationFile, "_fractal_bsp.json", "_generation.json");

   string generationBefore = "", generationRevision = "", json = "";
   string generationAfterRead = "", generationRevisionAfterRead = "";
   if(!ReadBspUtf8(generationFile, generationBefore)
      || !IsValidGeneration(generationBefore, generationRevision)
      || !ReadBspUtf8(filename, json)
      || !IsValidPayload(json, generationRevision)
      || !ReadBspUtf8(generationFile, generationAfterRead)
      || !IsValidGeneration(generationAfterRead, generationRevisionAfterRead)
      || generationBefore != generationAfterRead
      || generationRevision != generationRevisionAfterRead)
   {
      ClearDisplay();
      return;
   }

   string signature = ChanGetJsonValue(json, "revision") + "|"
      + generationRevision + "|"
      + IntegerToString(StringLen(json)) + "|" + IntegerToString(ChanSimpleTextChecksum(json))
      + "|" + (ShowCurrentTriggers ? "H1" : "H0") + "|" + (ShowWarnings ? "W1" : "W0")
      + "|" + (ShowPredictions ? "P1" : "P0") + "|" + (ShowLivePanel ? "L1" : "L0")
      + "|" + (AllowDisplayFixture ? "F1" : "F0");
   if(signature == g_signature) return;

   ObjectsDeleteAll(0, g_prefix);
   int triggerCount = ShowCurrentTriggers ? DrawArray(json, "markers", false) : 0;
   int warningCount = ShowWarnings ? DrawWarningArray(json, "warning_markers") : 0;
   int predictionCount = ShowPredictions ? DrawArray(json, "near_markers", true) : 0;
   DrawLiveBspPanel(json);
   // Publication is a grouped rename. Re-read both identities after drawing
   // so a concurrent generation switch cannot leave old points on the chart.
   string generationAfterDraw = "", generationRevisionAfterDraw = "", jsonAfterDraw = "";
   if(!ReadBspUtf8(generationFile, generationAfterDraw)
      || !IsValidGeneration(generationAfterDraw, generationRevisionAfterDraw)
      || generationAfterDraw != generationBefore
      || generationRevisionAfterDraw != generationRevision
      || !ReadBspUtf8(filename, jsonAfterDraw)
      || ChanGetJsonValue(jsonAfterDraw, "revision") != ChanGetJsonValue(json, "revision")
      || ChanGetJsonValue(jsonAfterDraw, "source_generation_revision") != generationRevision)
   {
      ClearDisplay();
      return;
   }
   DrawSnapshotStatus(StringFormat("一分钟L1当下买卖点   正式 %d   预警 %d   观察 %d", triggerCount, warningCount, predictionCount));
   g_signature = signature;
   ChartRedraw(0);
   PrintFormat("[BSP_CHART] triggered=%d warnings=%d predictions=%d file=%s", triggerCount, warningCount, predictionCount, filename);
}

string BspName(const string code)
{
   if(code=="1B") return "一买";
   if(code=="1S") return "一卖";
   if(code=="2B") return "二买";
   if(code=="2S") return "二卖";
   if(code=="3B") return "三买";
   if(code=="3S") return "三卖";
   if(code=="2B+3B") return "二三买";
   if(code=="2S+3S") return "二三卖";
   if(code=="PZBC_B" || code=="L0_PZBC_B") return "盘背买";
   if(code=="PZBC_S" || code=="L0_PZBC_S") return "盘背卖";
   return "";
}

void BspInactive(BspFocus &f,const string symbol,const string stage,const string detail)
{
   ZeroMemory(f);
   f.symbol=symbol;
   f.stage=stage;
   f.clock="--:--";
   f.detail=detail;
   f.ink=C'157,176,190';
   f.signal="等待数据";
   if(stage=="stale") f.signal="行情过期";
   if(stage=="connection_lost") { f.signal="连接中断"; f.ink=C'246,131,112'; }
   if(stage=="reconnecting") { f.signal="正在重连"; f.ink=C'238,175,72'; }
   if(stage=="connection_unknown") { f.signal="连接未知"; f.ink=C'238,175,72'; }
   if(stage=="monitor_stopped") { f.signal="监控停止"; f.source="已停止"; }
   if(stage=="wait") f.signal="等待结构";
   if(stage=="invalid") f.signal="已失效";
   if(stage=="error") { f.signal="核对异常"; f.ink=C'246,131,112'; }
   if(stage=="offline") { f.signal="监控暂停"; f.source="已暂停"; }
}

int BspParseRow(const string row,const bool monitorAlive,const string connectionStatus,BspFocus &f)
{
   string symbol=ChanGetJsonValue(row,"symbol");
   string stage=ChanGetJsonValue(row,"stage");
   if(!monitorAlive)
   {
      BspInactive(f,symbol,"monitor_stopped","等待启动 18 品种周期监控");
      return 7;
   }
   if(connectionStatus!="connected"
      && stage!="stale_formal" && stage!="stale_warning"
      && stage!="invalid" && stage!="error"
      && stage!="connection_lost" && stage!="reconnecting"
      && stage!="connection_unknown")
   {
      string connectionStage=(connectionStatus=="disconnected"?"connection_lost":
                             ((connectionStatus=="reconnecting" || connectionStatus=="starting")
                              ?"reconnecting":"connection_unknown"));
      BspInactive(f,symbol,connectionStage,"行情连接状态不可用");
      return 8;
   }
   BspInactive(f,symbol,stage,ChanGetJsonValue(row,"detail"));
   string clockText=ChanGetJsonValue(row,"clock");
   if(StringLen(clockText)>=16) f.clock=StringSubstr(clockText,11,5);
   string source=ChanGetJsonValue(row,"source");
   f.source=source=="minute"?"分钟":(source=="both"?"已复核":(source=="full"?"全历史":""));
   f.l1=ChanGetJsonValue(row,"l1");
   f.l2=ChanGetJsonValue(row,"l2");
   f.progress=ChanGetJsonValue(row,"progress");
   if(stage=="stale") return 8;
   if(stage=="connection_lost" || stage=="reconnecting" || stage=="connection_unknown") return 8;
   if(stage=="error") return 7;
   if(stage=="pending")
   {
      if(source=="minute") f.signal="等待计算";
      return 9;
   }
   if(stage=="wait") return 6;
   if(stage=="invalid") return 5;
   bool staleSignal=(stage=="stale_formal" || stage=="stale_warning");
   string effectiveStage=stage=="stale_formal"?"formal":(stage=="stale_warning"?"warning":stage);
   f.side=ChanGetJsonValue(row,"side");
   f.code=ChanGetJsonValue(row,"code");
   f.point_time=ChanParseDateTime(ChanGetJsonValue(row,"point_time"));
   f.signal_time=ChanParseDateTime(ChanGetJsonValue(row,"signal_time"));
   f.point_price=StringToDouble(ChanGetJsonValue(row,"point_price"));
   f.limit=StringToDouble(ChanGetJsonValue(row,"limit"));
   string type=BspName(f.code);
   if((effectiveStage!="formal" && effectiveStage!="warning" && effectiveStage!="near") || f.source==""
      || type=="" || !SideMatchesCode(f.side,f.code)
      || (effectiveStage=="formal" && !IsSupportedCode(f.code))
      || (effectiveStage!="near" && (f.point_time<=0 || f.point_price<=0 || f.signal_time<f.point_time))
      || f.signal_time>ChanParseDateTime(clockText))
   {
      BspInactive(f,symbol,"error","买卖点数据不完整");
      return 7;
   }
   f.ink=staleSignal?C'151,136,104':(effectiveStage=="warning"?WarningColor:(f.side=="buy"?BuyColor:SellColor));
   if(staleSignal)
   {
      // Keep freshness visible even when the compact panel truncates the label.
      string stateLabel=StringFind(f.detail,"完整结构待复核")>=0?"待复核":"已过期";
      f.signal=stateLabel+"·"+type+(effectiveStage=="formal"?"正式":"预警");
   }
   else f.signal=type+(effectiveStage=="formal"?" · 已出现":(effectiveStage=="warning"?" · 预警":" · 预期"));
   if(f.signal_time>0) f.clock=TimeToString(f.signal_time,TIME_MINUTES);
   return staleSignal?(effectiveStage=="formal"?3:4):(effectiveStage=="formal"?0:(effectiveStage=="warning"?1:2));
}

long g_panelWidth=-1,g_panelHeight=-1;

void PaintBspDashboard()
{
   g_panelWidth=ChartGetInteger(0,CHART_WIDTH_IN_PIXELS,0);
   g_panelHeight=ChartGetInteger(0,CHART_HEIGHT_IN_PIXELS,0);
   DrawBspBoard(g_rows,g_monitorAlive,g_connectionStatus);
   DrawBspFocus(g_focus,BspBoardWantsSingleHudHidden());
   ChartRedraw(0);
}

void RefreshBspChart()
{
   string json;
   if(!ReadBspUtf8(BSP_DASH_FILE,json) && !g_usingBoard && !FileIsExist(BSP_DASH_FILE))
   {
      RefreshStandalone();
      return;
   }
   if(!g_usingBoard)
   {
      if(g_signature!="") ObjectsDeleteAll(0,g_prefix);
      g_usingBoard=true;
   }
   bool valid=ChanGetJsonValue(json,"schema")=="chan_bsp_dashboard_m1_v1"
      && ChanGetJsonValue(json,"base_level")=="1M"
      && ChanGetJsonValue(json,"execution_allowed")=="false";
   long age=(long)TimeGMT()-StringToInteger(ChanGetJsonValue(json,"heartbeat"));
   bool monitorAlive=valid && ChanGetJsonValue(json,"monitor_alive")=="true"
      && age>=-2 && age<=15;
   string connectionStatus=ChanGetJsonValue(json,"connection_status");
   long linkAge=(long)TimeGMT()-StringToInteger(ChanGetJsonValue(json,"connection_heartbeat"));
   if(connectionStatus=="" || linkAge < -2 || linkAge > 30) connectionStatus="unavailable";
   string digest=ChanGetJsonValue(json,"digest");
   string signature=digest+(monitorAlive?"|monitor":"|stopped")+"|"+connectionStatus;
   int count=(int)StringToInteger(ChanGetJsonValue(json,"count"));
   if(!valid || count<1 || count>128 || StringLen(digest)!=64)
   {
      if(g_boardSignature=="error") return;
      g_boardSignature="error";
      g_monitorAlive=false;
      g_connectionStatus="unavailable";
      ArrayResize(g_rows,0);
      BspInactive(g_focus,_Symbol,"error","监控数据不可用");
      PaintBspDashboard();
      return;
   }
   if(signature==g_boardSignature) return;
   g_marketFresh=(int)StringToInteger(ChanGetJsonValue(json,"market_fresh_count"));
   g_structureFresh=(int)StringToInteger(ChanGetJsonValue(json,"structure_fresh_count"));
   if(g_marketFresh<0 || g_marketFresh>count || g_structureFresh<0 || g_structureFresh>g_marketFresh)
      connectionStatus="unavailable";
   string data=ChanExtractJsonArrayByKey(json,"rows");
   BspInactive(g_focus,_Symbol,"pending","当前品种未加入监控");
   ArrayResize(g_rows,count);
   int pos=0,used=0;
   while(used<count)
   {
      int start=StringFind(data,"{",pos);
      if(start<0) break;
      int end=ChanFindMatchingJsonChar(data,start,123,125);
      if(end<0) break;
      string row=StringSubstr(data,start,end-start+1);
      BspFocus f;
      int rank=BspParseRow(row,monitorAlive,connectionStatus,f);
      if(f.symbol=="") break;
      if(f.symbol==_Symbol) g_focus=f;
      g_rows[used].symbol=f.symbol;
      g_rows[used].signal=f.signal;
      g_rows[used].clock=f.clock;
      g_rows[used].detail=f.detail;
      g_rows[used].ink=f.ink;
      g_rows[used].rank=rank;
      used++;
      pos=end+1;
   }
   if(used!=count)
   {
      ArrayResize(g_rows,0);
      BspInactive(g_focus,_Symbol,"error","品种列表读取不完整");
      monitorAlive=false;
      connectionStatus="unavailable";
      signature="error";
   }
   g_monitorAlive=monitorAlive;
   g_connectionStatus=connectionStatus;
   g_boardSignature=signature;
   PaintBspDashboard();
}

void OnChartEvent(const int id,const long &lparam,const double &dparam,const string &sparam)
{
   if(!g_usingBoard) return;
   if(id==CHARTEVENT_OBJECT_CLICK)
   {
      if(BspFocusClick(sparam)) return;
      if(BspBoardClick(sparam)) PaintBspDashboard();
   }
   else if(id==CHARTEVENT_CHART_CHANGE &&
           (ChartGetInteger(0,CHART_WIDTH_IN_PIXELS,0)!=g_panelWidth ||
            ChartGetInteger(0,CHART_HEIGHT_IN_PIXELS,0)!=g_panelHeight))
      PaintBspDashboard();
}

int OnInit()
{
   // MT5 can initialize the new copy before unloading the old one.
   // Each copy draws the same M1 snapshot with its own object names.
   g_prefix = StringFormat("cbsp.%d.%I64u.", (int)_Period, GetTickCount64());
   g_signature = "";
   g_usingBoard=false;
   g_boardSignature="";
   IndicatorSetString(INDICATOR_SHORTNAME, "Chan BSP (M1)");
   if(!EventSetTimer(MathMax(1,RefreshSeconds)))
   {
      Print("[BSP_CHART] timer initialization failed");
      return INIT_FAILED;
   }
   RefreshBspChart();
   return INIT_SUCCEEDED;
}

void OnDeinit(const int reason)
{
   EventKillTimer();
   if(g_prefix != "") ObjectsDeleteAll(0, g_prefix);
}

void OnTimer() { RefreshBspChart(); }

int OnCalculate(const int rates_total, const int prev_calculated, const datetime &time[],
                const double &open[], const double &high[], const double &low[], const double &close[],
                const long &tick_volume[], const long &volume[], const int &spread[])
{
   return rates_total;
}
