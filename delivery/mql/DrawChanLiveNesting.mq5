// Causal, unconfirmed positioning forecasts only. This indicator has no order/trade API.
#property strict
#property indicator_chart_window
#property indicator_plots 0
#include "ChanMt5Common.mqh"

input string PositioningFile = "{SYMBOL}_KL_TYPE_K_1M_live_nesting.json";
input int RefreshSeconds = 2;
input color BuyColor = clrDeepSkyBlue;
input color SellColor = clrOrange;
input bool ShowInternalAnalysisPanel = true;
input int InternalPanelMaxRows = 10;

string g_signature = "";
string g_prefix = "";
bool g_source_stale = true;
datetime g_last_success_read = 0;
string g_data_status = "NOT_LOADED";
string g_data_clock = "-";

string UpperCopy(string value)
{
   StringToUpper(value);
   return value;
}

string FirstNonEmpty(string first, string second)
{
   if(ChanTrim(first) != "") return ChanTrim(first);
   return ChanTrim(second);
}

string ClipText(string value, int maxLength)
{
   value = ChanTrim(value);
   if(maxLength <= 3 || StringLen(value) <= maxLength) return value;
   return StringSubstr(value, 0, maxLength - 3) + "...";
}

string OptionalMetric(string value)
{
   value = ChanTrim(value);
   if(value == "" || value == "null" || value == "None") return "-";
   return value;
}

string MarkerStatusTitle(string bspCode, string status)
{
   string normalized = UpperCopy(status);
   if(normalized == "FORMAL_SHAPE_CONFIRMED")
      return bspCode + " STRUCTURE CONFIRMED (NON-EA)";
   if(normalized == "NATIVE_SEGMENT_ENDED")
      return bspCode + " SEGMENT ENDED / FORMAL BSP PENDING";
   return bspCode + " UNCONFIRMED PREDICTION " + normalized;
}

color MarkerStatusColor(string side, string status)
{
   string normalized = UpperCopy(status);
   if(normalized == "WITHDRAWN" || normalized == "EXPIRED" || normalized == "UNKNOWN" || normalized == "NATIVE_SEGMENT_ENDED")
      return clrSilver;
   if(normalized == "INVALIDATED") return clrTomato;
   return side == "buy" ? BuyColor : SellColor;
}

void UpdateDataStatusBanner(bool stale, string status, string clockText)
{
   string name = g_prefix + "data_status";
   if(ObjectFind(0, name) < 0) ObjectCreate(0, name, OBJ_LABEL, 0, 0, 0);
   string state = stale ? "STALE / RETAINED MARKERS" : FirstNonEmpty(status, "CURRENT");
   string text = "L0 forecast data: " + state + " | clock: " + FirstNonEmpty(clockText, "-");
   if(stale && g_last_success_read > 0)
      text += " | last read: " + TimeToString(g_last_success_read, TIME_DATE | TIME_SECONDS);
   ObjectSetInteger(0, name, OBJPROP_CORNER, CORNER_RIGHT_UPPER);
   ObjectSetInteger(0, name, OBJPROP_XDISTANCE, 12);
   ObjectSetInteger(0, name, OBJPROP_YDISTANCE, 18);
   ObjectSetInteger(0, name, OBJPROP_ANCHOR, ANCHOR_RIGHT_UPPER);
   ObjectSetString(0, name, OBJPROP_TEXT, text);
   ObjectSetString(0, name, OBJPROP_FONT, "Times New Roman");
   ObjectSetInteger(0, name, OBJPROP_FONTSIZE, 9);
   ObjectSetInteger(0, name, OBJPROP_COLOR, stale ? clrTomato : clrLightGray);
   ObjectSetInteger(0, name, OBJPROP_SELECTABLE, false);
   ObjectSetInteger(0, name, OBJPROP_HIDDEN, true);
   ObjectSetString(0, name, OBJPROP_TOOLTIP, text);
}

void MarkIssuedObjectsStale()
{
   int total = ObjectsTotal(0);
   for(int i = total - 1; i >= 0; i--)
   {
      string name = ObjectName(0, i);
      if(StringFind(name, g_prefix) != 0) continue;
      ENUM_OBJECT objectType = (ENUM_OBJECT)ObjectGetInteger(0, name, OBJPROP_TYPE);
      if(objectType != OBJ_ARROW && objectType != OBJ_TEXT) continue;
      ObjectSetInteger(0, name, OBJPROP_COLOR, clrSilver);
      string tooltip = ObjectGetString(0, name, OBJPROP_TOOLTIP);
      if(StringFind(tooltip, "STALE SOURCE") < 0)
         ObjectSetString(0, name, OBJPROP_TOOLTIP, tooltip + "\nSTALE SOURCE: file unavailable; marker retained at first hint.");
      if(objectType == OBJ_TEXT)
      {
         string label = ObjectGetString(0, name, OBJPROP_TEXT);
         if(StringFind(label, " [STALE]") < 0)
            ObjectSetString(0, name, OBJPROP_TEXT, label + " [STALE]");
      }
   }
}

string ResolveDataClock(string json)
{
   string value = ChanGetJsonValue(json, "data_clock");
   value = FirstNonEmpty(value, ChanGetJsonValue(json, "closed_cutoff"));
   value = FirstNonEmpty(value, ChanGetJsonValue(json, "cutoff"));
   value = FirstNonEmpty(value, ChanGetJsonValue(json, "generated_at"));
   value = FirstNonEmpty(value, ChanGetJsonValue(json, "updated_at"));
   return value;
}

void DrawInternalAnalysisPanel(string json)
{
   string background = g_prefix + "internal_panel_bg";
   string legacyTextName = g_prefix + "internal_panel_text";
   string linePrefix = g_prefix + "internal_panel_line_";
   if(!ShowInternalAnalysisPanel)
   {
      ObjectDelete(0, background);
      ObjectDelete(0, legacyTextName);
      for(int objectIndex = ObjectsTotal(0) - 1; objectIndex >= 0; objectIndex--)
      {
         string objectName = ObjectName(0, objectIndex);
         if(StringFind(objectName, linePrefix) == 0) ObjectDelete(0, objectName);
      }
      return;
   }

   string rows = ChanExtractJsonArrayByKey(json, "internal_evaluations");
   string panelLines[];
   int lineCount = 0;
   ArrayResize(panelLines, lineCount + 1);
   panelLines[lineCount++] = "L0 INTERNAL ANALYSIS - UNCONFIRMED / NON-EA";
   ArrayResize(panelLines, lineCount + 1);
   panelLines[lineCount++] = "data: " + FirstNonEmpty(g_data_status, "CURRENT") + " | clock: " + FirstNonEmpty(g_data_clock, "-");
   int p = 0;
   int shown = 0;
   int totalRows = 0;
   while(true)
   {
      int a = StringFind(rows, "{", p);
      if(a < 0) break;
      int b = ChanFindMatchingJsonChar(rows, a, 123, 125);
      if(b < 0) break;
      string row = StringSubstr(rows, a + 1, b - a - 1);
      p = b + 1;
      totalRows++;
      if(shown >= MathMax(1, InternalPanelMaxRows)) continue;

      string side = UpperCopy(ChanGetJsonValue(row, "side"));
      string segment = ChanGetJsonValue(row, "native_segment_idx");
      string pens = ChanGetJsonValue(row, "pen_count");
      string kind = FirstNonEmpty(ChanGetJsonValue(row, "internal_kind"), "UNCLASSIFIED");
      string status = FirstNonEmpty(ChanGetJsonValue(row, "status"), "UNKNOWN");
      string reason = FirstNonEmpty(ChanGetJsonValue(row, "reason"), "-");
      string areaA = OptionalMetric(ChanGetJsonValue(row, "area_a"));
      string areaC = OptionalMetric(ChanGetJsonValue(row, "area_c"));
      string cutoff = FirstNonEmpty(ChanGetJsonValue(row, "cutoff"), "-");
      string outer = ChanGetJsonValue(row, "outer_qualified");
      string fractal = ChanGetJsonValue(row, "fractal_confirmed");

      ArrayResize(panelLines, lineCount + 1);
      panelLines[lineCount++] = side + " seg#" + FirstNonEmpty(segment, "-") + " all-pens=" + FirstNonEmpty(pens, "-") +
         " " + kind + " " + status;
      ArrayResize(panelLines, lineCount + 1);
      panelLines[lineCount++] = "  A/C=" + areaA + "/" + areaC + " outer=" + FirstNonEmpty(outer, "-") +
         " fractal=" + FirstNonEmpty(fractal, "-") + " cutoff=" + cutoff;
      ArrayResize(panelLines, lineCount + 1);
      panelLines[lineCount++] = "  reason: " + ClipText(reason, 82);
      shown++;
   }
   if(totalRows == 0)
   {
      ArrayResize(panelLines, lineCount + 1);
      panelLines[lineCount++] = "No internal evaluations in current closed cutoff.";
   }
   if(totalRows > shown)
   {
      ArrayResize(panelLines, lineCount + 1);
      panelLines[lineCount++] = "... " + IntegerToString(totalRows - shown) + " more rows in JSON";
   }

   if(ObjectFind(0, background) < 0) ObjectCreate(0, background, OBJ_RECTANGLE_LABEL, 0, 0, 0);
   ObjectSetInteger(0, background, OBJPROP_CORNER, CORNER_LEFT_UPPER);
   ObjectSetInteger(0, background, OBJPROP_XDISTANCE, 10);
   ObjectSetInteger(0, background, OBJPROP_YDISTANCE, 18);
   ObjectSetInteger(0, background, OBJPROP_XSIZE, 680);
   ObjectSetInteger(0, background, OBJPROP_YSIZE, 16 + lineCount * 15);
   ObjectSetInteger(0, background, OBJPROP_BGCOLOR, clrBlack);
   ObjectSetInteger(0, background, OBJPROP_BORDER_TYPE, BORDER_FLAT);
   ObjectSetInteger(0, background, OBJPROP_COLOR, clrDimGray);
   ObjectSetInteger(0, background, OBJPROP_BACK, false);
   ObjectSetInteger(0, background, OBJPROP_SELECTABLE, false);
   ObjectSetInteger(0, background, OBJPROP_HIDDEN, true);

   // OBJ_LABEL does not reliably render embedded newlines. Keep one stable object per visible line.
   ObjectDelete(0, legacyTextName);
   for(int lineIndex = 0; lineIndex < lineCount; lineIndex++)
   {
      string textName = linePrefix + IntegerToString(lineIndex);
      if(ObjectFind(0, textName) < 0) ObjectCreate(0, textName, OBJ_LABEL, 0, 0, 0);
      ObjectSetInteger(0, textName, OBJPROP_CORNER, CORNER_LEFT_UPPER);
      ObjectSetInteger(0, textName, OBJPROP_XDISTANCE, 18);
      ObjectSetInteger(0, textName, OBJPROP_YDISTANCE, 24 + lineIndex * 15);
      ObjectSetString(0, textName, OBJPROP_TEXT, panelLines[lineIndex]);
      ObjectSetString(0, textName, OBJPROP_FONT, "Times New Roman");
      ObjectSetInteger(0, textName, OBJPROP_FONTSIZE, 9);
      ObjectSetInteger(0, textName, OBJPROP_COLOR, clrWhiteSmoke);
      ObjectSetInteger(0, textName, OBJPROP_SELECTABLE, false);
      ObjectSetInteger(0, textName, OBJPROP_HIDDEN, true);
      ObjectSetString(0, textName, OBJPROP_TOOLTIP, "All-pen L0 internal evaluations. Forecast display only; EA execution disabled.");
   }

   // Remove labels left by a previous update that displayed more evaluation rows.
   for(int objectIndex = ObjectsTotal(0) - 1; objectIndex >= 0; objectIndex--)
   {
      string objectName = ObjectName(0, objectIndex);
      if(StringFind(objectName, linePrefix) != 0) continue;
      int oldLineIndex = (int)StringToInteger(StringSubstr(objectName, StringLen(linePrefix)));
      if(oldLineIndex >= lineCount) ObjectDelete(0, objectName);
   }
}

void DrawPositioning()
{
   string json = "";
   string filename = ChanResolveTemplateFileName(PositioningFile);
   if(!ChanReadFileText(filename, json))
   {
      if(!g_source_stale) MarkIssuedObjectsStale();
      g_source_stale = true;
      UpdateDataStatusBanner(true, "FILE_MISSING", g_data_clock);
      ChartRedraw(0);
      return;
   }

   string payloadSymbol = FirstNonEmpty(ChanGetJsonValue(json, "symbol"), ChanGetJsonValue(json, "instrument"));
   if(payloadSymbol != "" && ChanSafeFileToken(payloadSymbol) != ChanSafeFileToken(_Symbol))
   {
      if(!g_source_stale) MarkIssuedObjectsStale();
      g_source_stale = true;
      UpdateDataStatusBanner(true, "SYMBOL_MISMATCH", "payload=" + payloadSymbol);
      ChartRedraw(0);
      return;
   }

   string signature = IntegerToString(StringLen(json)) + "|" + IntegerToString(ChanSimpleTextChecksum(json));
   if(signature == g_signature && !g_source_stale)
   {
      UpdateDataStatusBanner(false, g_data_status, g_data_clock);
      return;
   }

   g_source_stale = false;
   g_last_success_read = TimeCurrent();
   g_data_status = FirstNonEmpty(ChanGetJsonValue(json, "observation_status"),
      FirstNonEmpty(ChanGetJsonValue(json, "data_status"), "UNKNOWN"));
   string dataReason = ChanGetJsonValue(json, "status_reason");
   if(dataReason != "") g_data_status += " / " + dataReason;
   g_data_clock = ResolveDataClock(json);
   if(g_data_clock == "") g_data_clock = TimeToString(g_last_success_read, TIME_DATE | TIME_SECONDS) + " (read)";
   UpdateDataStatusBanner(false, g_data_status, g_data_clock);

   string markers = ChanExtractJsonArrayByKey(json, "display_markers");
   int p = 0;
   while(true)
   {
      int a = StringFind(markers, "{", p);
      if(a < 0) break;
      int b = ChanFindMatchingJsonChar(markers, a, 123, 125);
      if(b < 0) break;
      string row = StringSubstr(markers, a + 1, b - a - 1);
      p = b + 1;

      string id = ChanGetJsonValue(row, "alert_id");
      string side = ChanGetJsonValue(row, "side");
      string status = FirstNonEmpty(ChanGetJsonValue(row, "status"), "UNKNOWN");
      string bspCode = FirstNonEmpty(ChanGetJsonValue(row, "bsp_code"), side == "buy" ? "B" : "S");
      datetime when = ChanParseDateTime(ChanGetJsonValue(row, "hint_time"));
      double price = StringToDouble(ChanGetJsonValue(row, "hint_price"));
      if(id == "" || when <= 0 || price <= 0 || (side != "buy" && side != "sell")) continue;

      string normalized = UpperCopy(status);
      color c = MarkerStatusColor(side, normalized);
      string arrow = g_prefix + id;
      string label = arrow + "_text";
      if(ObjectFind(0, arrow) < 0) ObjectCreate(0, arrow, OBJ_ARROW, 0, when, price);
      // Existing objects never receive a new time/price: the first hint position is immutable.
      ObjectSetInteger(0, arrow, OBJPROP_ARROWCODE, normalized == "INVALIDATED" ? 251 : side == "buy" ? 241 : 242);
      ObjectSetInteger(0, arrow, OBJPROP_COLOR, c);
      ObjectSetInteger(0, arrow, OBJPROP_WIDTH, 2);
      ObjectSetInteger(0, arrow, OBJPROP_SELECTABLE, false);

      string internalKind = ChanGetJsonValue(row, "internal_kind");
      string penCount = ChanGetJsonValue(row, "pen_count");
      string areaA = ChanGetJsonValue(row, "area_a");
      string areaC = ChanGetJsonValue(row, "area_c");
      string statusReason = ChanGetJsonValue(row, "status_reason");
      string tooltip = MarkerStatusTitle(bspCode, normalized) +
         "\nFirst hint (immutable): " + ChanGetJsonValue(row, "hint_time") + " / " + ChanGetJsonValue(row, "hint_price") +
         "\nHistorical pivot: " + ChanGetJsonValue(row, "pivot_time") + " / " + ChanGetJsonValue(row, "pivot_price");
      if(internalKind != "") tooltip += "\nInternal kind: " + internalKind;
      if(penCount != "") tooltip += "\nL0 internal pens (all): " + penCount;
      if(areaA != "" || areaC != "") tooltip += "\nFull A/C area: " + OptionalMetric(areaA) + " / " + OptionalMetric(areaC);
      if(statusReason != "") tooltip += "\nStatus reason: " + statusReason;
      if(normalized == "FORMAL_SHAPE_CONFIRMED")
         tooltip += "\nStructure is confirmed; this forecast is still not an EA signal.";
      tooltip += "\nExecution: disabled";
      ObjectSetString(0, arrow, OBJPROP_TOOLTIP, tooltip);

      if(ObjectFind(0, label) < 0) ObjectCreate(0, label, OBJ_TEXT, 0, when, price);
      ObjectSetString(0, label, OBJPROP_TEXT, MarkerStatusTitle(bspCode, normalized));
      ObjectSetString(0, label, OBJPROP_FONT, "Times New Roman");
      ObjectSetInteger(0, label, OBJPROP_FONTSIZE, 9);
      ObjectSetInteger(0, label, OBJPROP_COLOR, c);
      ObjectSetInteger(0, label, OBJPROP_ANCHOR, side == "buy" ? ANCHOR_LEFT_UPPER : ANCHOR_LEFT_LOWER);
      ObjectSetInteger(0, label, OBJPROP_SELECTABLE, false);
      ObjectSetString(0, label, OBJPROP_TOOLTIP, tooltip);
   }

   DrawInternalAnalysisPanel(json);
   g_signature = signature;
   ChartRedraw(0);
}

int OnInit()
{
   g_prefix = ChanSafeFileToken(_Symbol) + "_live_nesting_";
   EventSetTimer(MathMax(1, RefreshSeconds));
   DrawPositioning();
   return INIT_SUCCEEDED;
}

void OnDeinit(const int reason)
{
   EventKillTimer();
   ChanDeleteObjectsByPrefix(g_prefix);
}

void OnTimer() { DrawPositioning(); }

int OnCalculate(const int rates_total, const int prev_calculated, const datetime &time[],
                const double &open[], const double &high[], const double &low[], const double &close[],
                const long &tick_volume[], const long &volume[], const int &spread[])
{
   return rates_total;
}
