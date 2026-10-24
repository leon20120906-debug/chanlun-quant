//+------------------------------------------------------------------+
//| DrawChanEaSignal.mq5                                             |
//| Draws Chan EA signal marker only. Does not trade or draw BSP.     |
//+------------------------------------------------------------------+
#property strict
#property indicator_chart_window
#property indicator_plots 0

#include "ChanMt5Common.mqh"

const bool   ShowEaSignal          = false; // hard-retired until the new official BSP contract is connected
input string EaSignalFileName      = "{SYMBOL}_KL_TYPE_K_1M_ea_signal.json";
input string EaPrefix              = "ea_signal_";

input color  EaBuyColor            = clrMagenta;
input color  EaSellColor           = clrGold;
input int    ArrowSize             = 2;
input int    TextFontSize          = 8;
input int    ArrowOffsetPoints     = 80;
input int    TextOffsetPoints      = 140;
input int    RefreshSeconds        = 1800;

string g_lastEaSignature = "";

string ExtractJsonObjectByKey(string json, string key)
{
   string keypat = "\"" + key + "\"";
   int kpos = StringFind(json, keypat);
   if(kpos < 0) return "";
   int openPos = StringFind(json, "{", kpos + StringLen(keypat));
   if(openPos < 0) return "";
   int closePos = ChanFindMatchingJsonChar(json, openPos, 123, 125);
   if(closePos < 0) return "";
   return StringSubstr(json, openPos + 1, closePos - openPos - 1);
}

bool IsDecimalDigits(string text)
{
   if(StringLen(text) == 0) return false;
   for(int i = 0; i < StringLen(text); i++)
   {
      int ch = StringGetCharacter(text, i);
      if(ch < 48 || ch > 57) return false;
   }
   return true;
}

int IndexedObjectSuffix(string objName, string head)
{
   if(StringLen(objName) <= StringLen(head)) return -1;
   if(StringFind(objName, head) != 0) return -1;
   string suffix = StringSubstr(objName, StringLen(head));
   if(!IsDecimalDigits(suffix)) return -1;
   return (int)StringToInteger(suffix);
}

bool SetObjectPointIfDifferent(string objName, int pointIndex, datetime pointTime, double pointPrice)
{
   datetime currentTime = ChanGetObjectPointTime(objName, pointIndex);
   double currentPrice = ChanGetObjectPointPrice(objName, pointIndex);
   if(currentTime == pointTime && ChanSamePrice(currentPrice, pointPrice))
      return false;
   ChanSetObjectPoint(objName, pointIndex, pointTime, pointPrice);
   return true;
}

bool SetIntegerPropertyIfDifferent(string objName, ENUM_OBJECT_PROPERTY_INTEGER propertyId, long value)
{
   long currentValue = ObjectGetInteger(0, objName, propertyId);
   if(currentValue == value) return false;
   ObjectSetInteger(0, objName, propertyId, value);
   return true;
}

bool SetStringPropertyIfDifferent(string objName, ENUM_OBJECT_PROPERTY_STRING propertyId, string value)
{
   string currentValue = ObjectGetString(0, objName, propertyId);
   if(currentValue == value) return false;
   ObjectSetString(0, objName, propertyId, value);
   return true;
}

string BuildSignalPrefix(string basePrefix, string slotName)
{
   string prefix = ChanTrim(basePrefix);
   if(StringLen(prefix) == 0)
      prefix = slotName + "_";
   return ChanSafeFileToken(_Symbol) + "_" + ChanResolveLevelToken() + "_" + prefix + slotName + "_";
}

string ResolveSignalJsonFileName(string templateText)
{
   string resolved = ChanResolveTemplateFileName(templateText);
   if(FileIsExist(resolved)) return resolved;

   string alt = resolved;
   string levelToken = ChanResolveLevelToken();
   if(levelToken != "KL_TYPE_K_1M" && StringFind(alt, levelToken) >= 0)
   {
      StringReplace(alt, levelToken, "KL_TYPE_K_1M");
      if(FileIsExist(alt)) return alt;
   }
   return resolved;
}

string ResolveSignalSide(string side, string eventType)
{
   side = ChanTrim(side);
   if(side == "buy" || side == "sell") return side;
   if(StringFind(eventType, "buy") >= 0) return "buy";
   if(StringFind(eventType, "sell") >= 0) return "sell";
   return "";
}

color ResolveEaColor(string side)
{
   if(side == "buy") return EaBuyColor;
   if(side == "sell") return EaSellColor;
   return clrWhite;
}

string ActionLabel(string action)
{
   if(action == "enter") return "ENTER";
   if(action == "prepare") return "PREP";
   if(action == "wait") return "WAIT";
   return action;
}

string SideLabel(string side)
{
   if(side == "buy") return "BUY";
   if(side == "sell") return "SELL";
   return side;
}

string EventTypeLabel(string eventType)
{
   eventType = ChanTrim(eventType);
   if(eventType == "third_buy") return "3B";
   if(eventType == "third_sell") return "3S";
   if(eventType == "second_buy") return "2B";
   if(eventType == "second_sell") return "2S";
   if(eventType == "first_buy_divergence") return "1B_DIV";
   if(eventType == "first_sell_divergence") return "1S_DIV";
   if(eventType == "center_below_zd_buy") return "CENTER_ZD_BUY";
   if(eventType == "center_above_zg_sell") return "CENTER_ZG_SELL";
   return eventType;
}

string L0Label(string l0Name)
{
   l0Name = ChanTrim(l0Name);
   if(StringFind(l0Name, "seg") == 0)
      return StringSubstr(l0Name, 3);
   return l0Name;
}

void UpsertSignalArrow(string arrowName, datetime anchorTime, double arrowPrice, int arrowCode, color markerColor, int &newObjects, int &updatedObjects, int &skippedObjects)
{
   if(ObjectFind(0, arrowName) < 0)
   {
      if(!ObjectCreate(0, arrowName, OBJ_ARROW, 0, anchorTime, arrowPrice))
      {
         PrintFormat("[Signals] failed to create arrow: %s err=%d", arrowName, GetLastError());
         return;
      }
      ObjectSetInteger(0, arrowName, OBJPROP_ARROWCODE, arrowCode);
      ObjectSetInteger(0, arrowName, OBJPROP_COLOR, markerColor);
      ObjectSetInteger(0, arrowName, OBJPROP_WIDTH, ArrowSize);
      ObjectSetInteger(0, arrowName, OBJPROP_SELECTABLE, false);
      ObjectSetInteger(0, arrowName, OBJPROP_HIDDEN, false);
      newObjects++;
      return;
   }

   bool changed = false;
   changed = SetObjectPointIfDifferent(arrowName, 0, anchorTime, arrowPrice) || changed;
   changed = SetIntegerPropertyIfDifferent(arrowName, OBJPROP_ARROWCODE, arrowCode) || changed;
   changed = SetIntegerPropertyIfDifferent(arrowName, OBJPROP_COLOR, markerColor) || changed;
   changed = SetIntegerPropertyIfDifferent(arrowName, OBJPROP_WIDTH, ArrowSize) || changed;
   changed = SetIntegerPropertyIfDifferent(arrowName, OBJPROP_SELECTABLE, false) || changed;
   changed = SetIntegerPropertyIfDifferent(arrowName, OBJPROP_HIDDEN, false) || changed;
   if(changed) updatedObjects++; else skippedObjects++;
}

void UpsertSignalText(string textName, datetime anchorTime, double textPrice, string labelText, color markerColor, int &newObjects, int &updatedObjects, int &skippedObjects)
{
   if(ObjectFind(0, textName) < 0)
   {
      if(!ObjectCreate(0, textName, OBJ_TEXT, 0, anchorTime, textPrice))
      {
         PrintFormat("[Signals] failed to create text: %s err=%d", textName, GetLastError());
         return;
      }
      ObjectSetString(0, textName, OBJPROP_TEXT, labelText);
      ObjectSetString(0, textName, OBJPROP_FONT, "Arial");
      ObjectSetInteger(0, textName, OBJPROP_FONTSIZE, TextFontSize);
      ObjectSetInteger(0, textName, OBJPROP_COLOR, markerColor);
      ObjectSetInteger(0, textName, OBJPROP_SELECTABLE, false);
      ObjectSetInteger(0, textName, OBJPROP_HIDDEN, false);
      newObjects++;
      return;
   }

   bool changed = false;
   changed = SetObjectPointIfDifferent(textName, 0, anchorTime, textPrice) || changed;
   changed = SetStringPropertyIfDifferent(textName, OBJPROP_TEXT, labelText) || changed;
   changed = SetStringPropertyIfDifferent(textName, OBJPROP_FONT, "Arial") || changed;
   changed = SetIntegerPropertyIfDifferent(textName, OBJPROP_FONTSIZE, TextFontSize) || changed;
   changed = SetIntegerPropertyIfDifferent(textName, OBJPROP_COLOR, markerColor) || changed;
   changed = SetIntegerPropertyIfDifferent(textName, OBJPROP_SELECTABLE, false) || changed;
   changed = SetIntegerPropertyIfDifferent(textName, OBJPROP_HIDDEN, false) || changed;
   if(changed) updatedObjects++; else skippedObjects++;
}

int DeleteStaleSignalObjects(string actualPrefix, int renderedSignalCount)
{
   int deleted = 0;
   string arrowHead = actualPrefix + "arrow_";
   string textHead = actualPrefix + "text_";
   int total = ObjectsTotal(0);
   for(int i = total - 1; i >= 0; i--)
   {
      string objName = ObjectName(0, i);
      int objectIndex = IndexedObjectSuffix(objName, arrowHead);
      if(objectIndex < 0) objectIndex = IndexedObjectSuffix(objName, textHead);
      if(objectIndex >= renderedSignalCount)
      {
         ObjectDelete(0, objName);
         deleted++;
      }
   }
   return deleted;
}

int DrawSignalObject(string actualPrefix, int renderedSignalCount, string sourceLabel, string action, string side, string eventType, string timeText, string priceText, string l0Name, color markerColor, int &newObjects, int &updatedObjects, int &skippedObjects)
{
   datetime anchorTime = ChanParseDateTime(timeText);
   double anchorPrice = (priceText == "" ? 0.0 : StringToDouble(priceText));
   if(anchorTime == 0 || anchorPrice == 0.0) return renderedSignalCount;

   double sideShift = (side == "buy" ? -1.0 : 1.0);
   double arrowPrice = anchorPrice + sideShift * ArrowOffsetPoints * _Point;
   double textPrice = anchorPrice + sideShift * TextOffsetPoints * _Point;
   int arrowCode = (side == "buy" ? 233 : 234);

   string arrowName = actualPrefix + "arrow_" + IntegerToString(renderedSignalCount);
   UpsertSignalArrow(arrowName, anchorTime, arrowPrice, arrowCode, markerColor, newObjects, updatedObjects, skippedObjects);

   string labelText = sourceLabel + " " + SideLabel(side) + " " + ActionLabel(action) + " " + EventTypeLabel(eventType);
   if(StringLen(l0Name) > 0) labelText += " L0#" + L0Label(l0Name);
   string textName = actualPrefix + "text_" + IntegerToString(renderedSignalCount);
   UpsertSignalText(textName, anchorTime, textPrice, labelText, markerColor, newObjects, updatedObjects, skippedObjects);
   return renderedSignalCount + 1;
}

bool DrawEaSignalFromJson()
{
   string actualPrefix = BuildSignalPrefix(EaPrefix, "EA");
   if(!ShowEaSignal)
   {
      ChanDeleteObjectsByPrefix(actualPrefix);
      g_lastEaSignature = "";
      return true;
   }

   string fileName = ResolveSignalJsonFileName(EaSignalFileName);
   string json = "";
   if(!ChanReadFileText(fileName, json))
   {
      PrintFormat("[EA-SIGNAL] JSON open failed: %s", fileName);
      return false;
   }
   json = ChanTrim(json);
   string signature = fileName + "|" + IntegerToString(StringLen(json)) + "|" + IntegerToString(ChanSimpleTextChecksum(json));
   if(signature == g_lastEaSignature) return false;

   string status = ChanGetJsonValue(json, "status");
   if(status != "ok")
   {
      ChanDeleteObjectsByPrefix(actualPrefix);
      g_lastEaSignature = signature;
      PrintFormat("[EA-SIGNAL] status=%s file=%s", status, fileName);
      return true;
   }

   string obj = ExtractJsonObjectByKey(json, "signal");
   if(StringLen(obj) == 0)
   {
      ChanDeleteObjectsByPrefix(actualPrefix);
      g_lastEaSignature = signature;
      return true;
   }

   string side = ResolveSignalSide(ChanGetJsonValue(obj, "side"), ChanGetJsonValue(obj, "setup_type"));
   string action = ChanTrim(ChanGetJsonValue(obj, "action"));
   if((side != "buy" && side != "sell") || action != "enter")
   {
      ChanDeleteObjectsByPrefix(actualPrefix);
      g_lastEaSignature = signature;
      return true;
   }

   int newObjects = 0;
   int updatedObjects = 0;
   int skippedObjects = 0;
   int renderedSignals = DrawSignalObject(
      actualPrefix,
      0,
      "EA",
      action,
      side,
      ChanGetJsonValue(obj, "setup_type"),
      ChanGetJsonValue(obj, "anchor_time"),
      ChanGetJsonValue(obj, "anchor_price"),
      "",
      ResolveEaColor(side),
      newObjects,
      updatedObjects,
      skippedObjects
   );
   int deletedObjects = DeleteStaleSignalObjects(actualPrefix, renderedSignals);
   g_lastEaSignature = signature;
   PrintFormat("[EA-SIGNAL] rendered %d signal from %s (new=%d updated=%d skipped=%d deleted=%d)", renderedSignals, fileName, newObjects, updatedObjects, skippedObjects, deletedObjects);
   return true;
}

bool DrawAllEaSignals()
{
   return DrawEaSignalFromJson();
}

int OnInit()
{
   DrawAllEaSignals();
   if(RefreshSeconds > 0)
      EventSetTimer(RefreshSeconds);
   return INIT_SUCCEEDED;
}

int OnCalculate(const int rates_total, const int prev_calculated, const datetime &time[], const double &open[], const double &high[], const double &low[], const double &close[], const long &tick_volume[], const long &volume[], const int &spread[])
{
   // Heavy JSON parsing and object updates are timer-driven. Running them on
   // every calculation/tick makes chart loading and scrolling unnecessarily slow.
   return rates_total;
}

void OnTimer()
{
   DrawAllEaSignals();
}

void OnDeinit(const int reason)
{
   EventKillTimer();
}
