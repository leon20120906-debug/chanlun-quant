//+------------------------------------------------------------------+
//| DrawChanSidepathCentersL0L4.mq5                                  |
//| Independent L0-L4 center renderer for the optimized sidepath.    |
//+------------------------------------------------------------------+
#property strict
#property indicator_chart_window
#property indicator_plots 0

#include "ChanMt5Common.mqh"

input bool ShowL0Centers = false;
input bool ShowL1Centers = true;
input bool ShowL2Centers = true;
input bool ShowL3Centers = false;
input bool ShowL4Centers = false;

input string L0CenterFile = "{SYMBOL}_KL_TYPE_K_1M_L0_centers.json";
input string L1CenterFile = "{SYMBOL}_KL_TYPE_K_1M_L1_centers.json";
input string L2CenterFile = "{SYMBOL}_KL_TYPE_K_1M_L2_centers.json";
input string L3CenterFile = "{SYMBOL}_KL_TYPE_K_1M_L3_centers.json";
input string L4CenterFile = "{SYMBOL}_KL_TYPE_K_1M_L4_centers.json";
input string GenerationFile = "{SYMBOL}_KL_TYPE_K_1M_generation.json";

input color L0CenterColor = clrSilver;
input color L1CenterColor = clrYellow;
input color L2CenterColor = clrWhite;
input color L3CenterColor = clrOrange;
input color L4CenterColor = clrMagenta;
input int CenterDisplayCount = 20;
input bool ShowCenterLabels = false;
input bool FillCenters = false;
input int RefreshSeconds = 1800;
input bool RequireGenerationConsistency = true;
input bool DeleteObjectsOnRemove = true;

const string CENTER_RENDER_CONTRACT_V2 = "CENTER_RENDER_CONTRACT_V2|all_state_centers_preview_v1";
const string FORMING_CENTER_SCHEMA = "chan_forming_centers_v1";
const string FORMING_CENTER_FILE = "{SYMBOL}_KL_TYPE_K_1M_forming_centers.json";
const int FORMING_CENTER_MAX_BOXES = 512;

struct FORMING_CENTER_BOX
{
   int level;
   datetime startTime;
   datetime endTime;
   double zd;
   double zg;
   int segmentCount;
   string kind;
};

string g_formingRevision = "";
string g_formingGeneration = "";
int g_formingCountL0 = 0;
int g_formingCountL1 = 0;
int g_formingCountL2 = 0;
datetime g_formingNextCheck = 0;
string g_formingJson = "";

string g_expectedL0 = "";
string g_expectedL1 = "";
string g_expectedL2 = "";
string g_expectedL3 = "";
string g_expectedL4 = "";
string g_generationRevision = "";
string g_lastValidatedGenerationRevision = "";
datetime g_lastGenerationWarning = 0;
bool g_disabledCleanupL0 = false;
bool g_disabledCleanupL1 = false;
bool g_disabledCleanupL2 = false;
bool g_disabledCleanupL3 = false;
bool g_disabledCleanupL4 = false;

enum ENUM_CENTER_DRAW_RESULT
{
   DRAW_CENTER_FAILED = 0,
   DRAW_CENTER_UNCHANGED = 1,
   DRAW_CENTER_UPDATED = 2
};

enum ENUM_CENTER_REACTIVATE_RESULT
{
   CENTER_REACTIVATE_OK = 1,
   CENTER_REACTIVATE_STRUCTURE = -1,
   CENTER_REACTIVATE_VISIBILITY = -2
};

enum ENUM_CENTER_STATE
{
   CENTER_STATE_STARTUP = 0,
   CENTER_STATE_GENERATION = 1,
   CENTER_STATE_PROBE = 2,
   CENTER_STATE_READ = 3,
   CENTER_STATE_PARSE = 4,
   CENTER_STATE_VERIFY = 5,
   CENTER_STATE_HIDE_OLD = 6,
   CENTER_STATE_SHOW_NEW = 7,
   CENTER_STATE_CLEANUP = 8,
   CENTER_STATE_ROLLBACK = 9,
   CENTER_STATE_IDLE = 10,
   CENTER_STATE_CACHE_CHECK = 11,
   CENTER_STATE_COMMIT = 12,
   CENTER_STATE_HIDE_MISMATCH = 13,
   CENTER_STATE_REACTIVATE = 14
};

const string CENTER_BANK_A = "A";
const string CENTER_BANK_B = "B";
const int CENTER_PHASE_BUILD = 1;
const int CENTER_PHASE_COMMIT = 2;
const int CENTER_PHASE_SHOW = 3;
const int CENTER_PHASE_HIDE = 4;
const int CENTER_PHASE_CLEANUP = 5;

ENUM_CENTER_STATE g_centerState = CENTER_STATE_STARTUP;
string g_centerActiveBank = CENTER_BANK_A;
string g_centerStagingBank = CENTER_BANK_B;
string g_centerOwnerKey = "";
string g_centerGateKey = "";
string g_centerManifestKey = "";
string g_centerPendingKey = "";
int g_centerOwnerValue = 0;
int g_centerStoredOwnerValue = 0;
int g_centerCommittedGeneration = 0;
bool g_centerOwnerLoaded = false;
bool g_centerManifestLoaded = false;
bool g_centerManifestCommit = false;
bool g_centerPending = false;
datetime g_centerLastCompletedAt = 0;
datetime g_centerNextRetryAt = 0;
int g_centerConsecutiveFailures = 0;
string g_centerGeneration = "";
string g_centerProbeRevision[5];
bool g_centerEnabled[5];
int g_centerStagedCount[5];
int g_centerCommittedCount[5];
int g_centerOldCount[5];
int g_centerCommittedRevision[5];
int g_centerStageLevel = 0;
int g_centerReadLevel = 0;
int g_centerVerifyLevel = 0;
int g_centerSwapCursor = 0;
int g_centerPendingPhase = CENTER_PHASE_BUILD;
int g_centerCleanupCursor = -1;
int g_centerCleanupOps = 0;
string g_centerCleanupBank = "";
bool g_centerCleanupLegacy = false;
string g_centerParseJson = "";
string g_centerParseInner = "";
string g_centerParseLevel = "";
string g_centerParseBank = "";
int g_centerParsePos = 0;
int g_centerParseTotal = 0;
int g_centerParseSkip = 0;
int g_centerParseParsed = 0;
int g_centerParseRendered = 0;
uint g_centerParseStartedAt = 0;
int g_centerObjectOps = 0;
string g_centerPendingTargetBank = "";
int g_centerPendingTargetCounts[5];
bool g_centerRecoveryCleanup = false;
bool g_centerCleanupCommit = false;
bool g_centerCommitDurable = false;
bool g_centerShowCheckpointPending = false;
bool g_centerHideCheckpointPending = false;
bool g_centerPendingBackupValid = false;
int g_centerPendingBackupTarget = -1;
int g_centerPendingBackupPhase = CENTER_PHASE_BUILD;
int g_centerPendingBackupLevel = 0;
int g_centerPendingBackupCursor = 0;
int g_centerPendingBackupCount[5];
int g_centerPendingBackupOldCount[5];
string g_centerOldBank = "";
bool g_centerManifestBackupValid = false;
string g_centerManifestBackupBank = CENTER_BANK_A;
int g_centerManifestBackupGeneration = 0;
bool g_centerManifestBackupLabels = false;
bool g_centerManifestBackupEnabled[5];
int g_centerManifestBackupCount[5];
int g_centerManifestBackupRevision[5];
datetime g_centerManifestBackupGate = 0;
int g_centerMismatchCount[5];
string g_centerMismatchBank = "";
int g_centerMismatchLevel = 0;
int g_centerMismatchCursor = 0;
int g_centerMismatchScanCursor = -1;
int g_centerCacheCheckLevel = 0;
int g_centerCacheCheckIndex = 0;
int g_centerCacheCheckOps = 0;
bool g_centerCacheCheckFailed = false;
bool g_centerCacheCheckForUnchanged = false;
bool g_centerRepairRequired = false;
// A show-failure rollback with a valid committed manifest can validate the
// restored bank after the failed target has been removed.  Keep this as a
// timer-state flag; OnInit and cleanup remain free of full object scans.
bool g_centerValidateCacheOnStartup = false;
int g_centerReactivateLevel = 0;
int g_centerReactivateIndex = 0;
ENUM_CENTER_STATE g_centerAfterReactivate = CENTER_STATE_IDLE;
const int CENTER_WORK_TIMER_MS = 50;
int g_centerTimerMode = 0; // 0=off, 1=50ms work, 2=idle/retry, 3=one-second work fallback
int g_centerTimerSeconds = 0;
bool g_centerCleanupExact = false;
int g_centerCleanupLevel = 0;
int g_centerCleanupIndex = 0;
int g_centerCleanupMetaLevel = 0;
int g_centerCleanupScanType = 0;
int g_centerCleanupScanTotal = -1;
int g_centerMismatchScanType = 0;
int g_centerMismatchScanTotal = -1;
ulong g_centerCycleStartedUs = 0;
ulong g_centerStartupStartedUs = 0;
bool g_centerStartupTiming = false;
bool g_centerCycleOwnedByInstance = false;
bool g_centerFirstVisibleLogged = false;
bool g_centerAllVisibleLogged = false;
string g_centerCycleKind = "";
string g_centerCleanupReason = "";

int EffectiveCenterRefreshSeconds()
{
   if(RefreshSeconds <= 0)
      return 0;
   return MathMin(RefreshSeconds, 30);
}

datetime CenterClockNow()
{
   return TimeLocal();
}

int CenterRetryDelaySeconds()
{
   int delaySeconds = 60;
   for(int index = 1; index < g_centerConsecutiveFailures && index < 5; index++)
      delaySeconds *= 2;
   return MathMin(delaySeconds, 1800);
}

void CenterRegisterFailure(const string reason)
{
   g_centerConsecutiveFailures++;
   g_centerNextRetryAt = CenterClockNow() + CenterRetryDelaySeconds();
   PrintFormat("[SIDE_PATH_CENTER_RUNTIME] CENTER_FAILED symbol=%s stage=%d reason=%s retry=%I64d",
               _Symbol, (int)g_centerState, reason, (long)g_centerNextRetryAt);
}

void CenterClearFailureBackoff()
{
   g_centerConsecutiveFailures = 0;
   g_centerNextRetryAt = 0;
}

string CenterBankPrefix(const string bank, const string level)
{
   return ChanSafeFileToken(_Symbol) + "_sidepath_center_" + bank + "_" + level + "_";
}

string FormingCenterPrefix(const int level)
{
   return StringFormat("CFC_%08X_%I64X_L%d_",
                       ChanSimpleTextChecksum(_Symbol), ChartID(), level);
}

int FormingDiscoverCount(const int level)
{
   string prefix = FormingCenterPrefix(level);
   for(int index = 0; index < FORMING_CENTER_MAX_BOXES; index++)
      if(ObjectFind(0, prefix + IntegerToString(index)) < 0)
         return index;
   return FORMING_CENTER_MAX_BOXES;
}

bool FormingClearLevel(const int level, int &count)
{
   string prefix = FormingCenterPrefix(level);
   int limit = MathMax(count, FormingDiscoverCount(level));
   bool changed = false;
   for(int index = 0; index < limit; index++)
   {
      string name = prefix + IntegerToString(index);
      if(ObjectFind(0, name) >= 0)
         changed = ObjectDelete(0, name) || changed;
   }
   count = 0;
   return changed;
}

bool FormingClear()
{
   bool changed = FormingClearLevel(0, g_formingCountL0);
   changed = FormingClearLevel(1, g_formingCountL1) || changed;
   changed = FormingClearLevel(2, g_formingCountL2) || changed;
   g_formingRevision = "";
   g_formingGeneration = "";
   g_formingJson = "";
   return changed;
}

bool FormingDigestMatches(const string &json, const string revision)
{
   // The writer uses sorted, compact UTF-8 JSON. Only the top-level revision
   // is omitted from its digest, and sorts before "schema".
   string field = "\"revision\":\"" + revision + "\",";
   int pos = StringFind(json, field);
   if(pos < 0 || StringFind(json, field, pos+1) >= 0) return false;
   string body = StringSubstr(json,0,pos)+StringSubstr(json,pos+StringLen(field));
   uchar bytes[], key[], digest[];
   int n = StringToCharArray(body,bytes,0,WHOLE_ARRAY,CP_UTF8);
   if(n <= 1 || ArrayResize(bytes,n-1)!=n-1 ||
      CryptEncode(CRYPT_HASH_SHA256,bytes,key,digest)!=32) return false;
   string hash = "sha256:";
   for(int i=0;i<32;i++) hash+=StringFormat("%02x",(int)digest[i]);
   return hash==revision;
}

bool FormingTimeTextValid(const string text)
{
   return StringLen(text) == 19 &&
      StringGetCharacter(text, 4) == 46 && StringGetCharacter(text, 7) == 46 &&
      StringGetCharacter(text, 10) == 32 &&
      StringGetCharacter(text, 13) == 58 && StringGetCharacter(text, 16) == 58;
}

bool FormingRevisionValid(const string value)
{
   if(StringLen(value) != 71 || StringSubstr(value, 0, 7) != "sha256:")
      return false;
   for(int index = 7; index < 71; index++)
   {
      int ch = StringGetCharacter(value, index);
      if(!((ch >= 48 && ch <= 57) || (ch >= 97 && ch <= 102)))
         return false;
   }
   return true;
}

bool FormingReadGeneration(string &revision)
{
   revision = "";
   string json = "";
   string fileName = ChanResolveTemplateFileName(GenerationFile);
   if(!CenterReadFileText(fileName, json) ||
      ChanGetJsonValue(json, "schema_version") != "sidepath_mt5_generation_v1" ||
      ChanGetJsonValue(json, "symbol") != _Symbol ||
      ChanGetJsonValue(json, "base_level") != "1M")
      return false;
   revision = ChanGetJsonValue(json, "revision");
   return FormingRevisionValid(revision);
}

bool FormingObjectsComplete()
{
   if(g_formingCountL0 > 0 &&
      (ObjectFind(0, FormingCenterPrefix(0) + "0") < 0 ||
       ObjectFind(0, FormingCenterPrefix(0) + IntegerToString(g_formingCountL0 - 1)) < 0))
      return false;
   if(g_formingCountL1 > 0 &&
      (ObjectFind(0, FormingCenterPrefix(1) + "0") < 0 ||
       ObjectFind(0, FormingCenterPrefix(1) + IntegerToString(g_formingCountL1 - 1)) < 0))
      return false;
   if(g_formingCountL2 > 0 &&
      (ObjectFind(0, FormingCenterPrefix(2) + "0") < 0 ||
       ObjectFind(0, FormingCenterPrefix(2) + IntegerToString(g_formingCountL2 - 1)) < 0))
      return false;
   return true;
}

bool FormingBoxUpsert(const FORMING_CENTER_BOX &box, const int index)
{
   string name = FormingCenterPrefix(box.level) + IntegerToString(index);
   if(ObjectFind(0, name) < 0 &&
      !ObjectCreate(0, name, OBJ_RECTANGLE, 0, box.startTime, box.zg, box.endTime, box.zd))
      return false;
   ObjectSetInteger(0, name, OBJPROP_TIME, 0, box.startTime);
   ObjectSetDouble(0, name, OBJPROP_PRICE, 0, box.zg);
   ObjectSetInteger(0, name, OBJPROP_TIME, 1, box.endTime);
   ObjectSetDouble(0, name, OBJPROP_PRICE, 1, box.zd);
   ObjectSetInteger(0, name, OBJPROP_COLOR, CenterLevelColor(box.level));
   ObjectSetInteger(0, name, OBJPROP_WIDTH, 1);
   ObjectSetInteger(0, name, OBJPROP_STYLE, STYLE_DASH);
   ObjectSetInteger(0, name, OBJPROP_FILL, false);
   ObjectSetInteger(0, name, OBJPROP_BACK, true);
   ObjectSetInteger(0, name, OBJPROP_SELECTABLE, false);
   ObjectSetInteger(0, name, OBJPROP_HIDDEN, false);
   ObjectSetInteger(0, name, OBJPROP_TIMEFRAMES, OBJ_ALL_PERIODS);
   string state = box.kind == "provisional" ? "划分待定·仅观察" : "生成中·仅观察";
   ObjectSetString(0, name, OBJPROP_TOOLTIP,
                   StringFormat("L%d %s | %d段", box.level, state, box.segmentCount));
   return ObjectGetInteger(0, name, OBJPROP_TYPE) == OBJ_RECTANGLE;
}

bool FormingParse(const string json, FORMING_CENTER_BOX &boxes[],
                  string &revision, string &generation)
{
   ArrayResize(boxes, 0);
   revision = ChanGetJsonValue(json, "revision");
   generation = ChanGetJsonValue(json, "source_generation_revision");
   string countText = ChanGetJsonValue(json, "count");
   if(ChanGetJsonValue(json, "schema") != FORMING_CENTER_SCHEMA ||
      ChanGetJsonValue(json, "symbol") != _Symbol ||
      ChanGetJsonValue(json, "base_level") != "1M" ||
      ChanGetJsonValue(json, "display_only") != "true" ||
      ChanGetJsonValue(json, "execution_allowed") != "false" ||
      !FormingRevisionValid(revision) || !FormingRevisionValid(generation) ||
      !CenterDigits(countText) || !FormingDigestMatches(json, revision))
      return false;
   int expected = (int)StringToInteger(countText);
   if(expected < 0 || expected > FORMING_CENTER_MAX_BOXES)
      return false;
   string inner = ChanExtractJsonArrayByKey(json, "boxes");
   if(expected > 0 && inner == "")
      return false;
   int pos = 0;
   while(true)
   {
      int start = StringFind(inner, "{", pos);
      if(start < 0)
         break;
      int end = ChanFindMatchingJsonChar(inner, start, 123, 125);
      if(end < 0)
         return false;
      string row = StringSubstr(inner, start + 1, end - start - 1);
      pos = end + 1;
      string levelText = ChanGetJsonValue(row, "level");
      int level = levelText == "L0" ? 0 : (levelText == "L1" ? 1 : (levelText == "L2" ? 2 : -1));
      string startText = ChanGetJsonValue(row, "start_time");
      string endText = ChanGetJsonValue(row, "end_time");
      string count = ChanGetJsonValue(row, "segment_count");
      string kind = ChanGetJsonValue(row, "kind");
      string zdText = ChanGetJsonValue(row, "zd");
      string zgText = ChanGetJsonValue(row, "zg");
      double zd = StringToDouble(zdText);
      double zg = StringToDouble(zgText);
      datetime startTime = ChanParseDateTime(startText);
      datetime endTime = ChanParseDateTime(endText);
      if(level < 0 || !FormingTimeTextValid(startText) || !FormingTimeTextValid(endText) ||
         startTime <= 0 || endTime <= startTime || zdText == "" || zgText == "" ||
         !MathIsValidNumber(zd) || !MathIsValidNumber(zg) || zg <= zd ||
         !CenterDigits(count) || StringToInteger(count) < 3 || StringToInteger(count) >= 9 ||
         (kind != "forming" && kind != "provisional") ||
         ChanGetJsonValue(row, "watch_only") != "true" ||
         ChanGetJsonValue(row, "is_sure") != "false" ||
         ChanGetJsonValue(row, "eligible_for_leave_based_bsp") != "false")
         return false;
      int size = ArraySize(boxes);
      if(size >= expected || ArrayResize(boxes, size + 1) != size + 1)
         return false;
      boxes[size].level = level;
      boxes[size].startTime = startTime;
      boxes[size].endTime = endTime;
      boxes[size].zd = zd;
      boxes[size].zg = zg;
      boxes[size].segmentCount = (int)StringToInteger(count);
      boxes[size].kind = kind;
   }
   return ArraySize(boxes) == expected;
}

void FormingSchedule()
{
   int interval = EffectiveCenterRefreshSeconds();
   g_formingNextCheck = interval > 0 ? CenterClockNow() + interval : D'3000.01.01';
}

bool FormingDue()
{
   return g_formingNextCheck <= 0 || CenterClockNow() >= g_formingNextCheck;
}

void FormingRefresh()
{
   if(!FormingDue())
      return;
   string generation = "";
   string json = "";
   string fileName = ChanResolveTemplateFileName(FORMING_CENTER_FILE);
   if(!FormingReadGeneration(generation) || !CenterReadFileText(fileName, json))
   {
      if(FormingClear()) ChartRedraw();
      FormingSchedule();
      return;
   }
   string revision = "";
   string sourceGeneration = "";
   revision = ChanGetJsonValue(json, "revision");
   sourceGeneration = ChanGetJsonValue(json, "source_generation_revision");
   if(revision == g_formingRevision && generation == g_formingGeneration &&
      json == g_formingJson && sourceGeneration == generation &&
      FormingObjectsComplete())
   {
      FormingSchedule();
      return;
   }
   FORMING_CENTER_BOX boxes[];
   if(!FormingParse(json, boxes, revision, sourceGeneration) || sourceGeneration != generation)
   {
      if(FormingClear()) ChartRedraw();
      FormingSchedule();
      return;
   }
   string generationAfter = "";
   string verifyJson = "";
   if(!FormingReadGeneration(generationAfter) || generationAfter != generation ||
      !CenterReadFileText(fileName, verifyJson) ||
      verifyJson != json)
   {
      if(FormingClear()) ChartRedraw();
      FormingSchedule();
      return;
   }
   int nextL0 = 0;
   int nextL1 = 0;
   int nextL2 = 0;
   bool ok = true;
   for(int index = 0; index < ArraySize(boxes); index++)
   {
      int level = boxes[index].level;
      if(!CenterLevelEnabled(level))
         continue;
      int position = level == 0 ? nextL0++ : (level == 1 ? nextL1++ : nextL2++);
      if(!FormingBoxUpsert(boxes[index], position))
      {
         ok = false;
         break;
      }
   }
   if(!ok)
   {
      if(FormingClear()) ChartRedraw();
      FormingSchedule();
      return;
   }
   for(int index = nextL0; index < g_formingCountL0; index++)
      ObjectDelete(0, FormingCenterPrefix(0) + IntegerToString(index));
   for(int index = nextL1; index < g_formingCountL1; index++)
      ObjectDelete(0, FormingCenterPrefix(1) + IntegerToString(index));
   for(int index = nextL2; index < g_formingCountL2; index++)
      ObjectDelete(0, FormingCenterPrefix(2) + IntegerToString(index));
   g_formingCountL0 = nextL0;
   g_formingCountL1 = nextL1;
   g_formingCountL2 = nextL2;
   g_formingRevision = revision;
   g_formingGeneration = generation;
   g_formingJson = json;
   PrintFormat("[FORMING_CENTER] symbol=%s generation=%s L0=%d L1=%d L2=%d",
               _Symbol, generation, nextL0, nextL1, nextL2);
   ChartRedraw();
   FormingSchedule();
}

string CenterPrefix(string level)
{
   return CenterBankPrefix(g_centerActiveBank, level);
}

string CenterBankName(const bool active)
{
   return active ? g_centerActiveBank : g_centerStagingBank;
}

bool CenterBankValid(const string bank)
{
   return bank == CENTER_BANK_A || bank == CENTER_BANK_B;
}

bool CenterObjectNamesMayCollide(const string left, const string right)
{
   if(left == right)
      return true;
   return StringLen(left) >= 63 && StringLen(right) >= 63 &&
      StringSubstr(left, 0, 63) == StringSubstr(right, 0, 63);
}

string CenterLevelFile(const int level)
{
   if(level == 0) return L0CenterFile;
   if(level == 1) return L1CenterFile;
   if(level == 2) return L2CenterFile;
   if(level == 3) return L3CenterFile;
   return L4CenterFile;
}

color CenterLevelColor(const int level)
{
   if(level == 0) return L0CenterColor;
   if(level == 1) return L1CenterColor;
   if(level == 2) return L2CenterColor;
   if(level == 3) return L3CenterColor;
   return L4CenterColor;
}

bool CenterLevelEnabled(const int level)
{
   if(level == 0) return ShowL0Centers;
   if(level == 1) return ShowL1Centers;
   if(level == 2) return ShowL2Centers;
   if(level == 3) return ShowL3Centers;
   return ShowL4Centers;
}

string CenterChartKey(const string prefix)
{
   return prefix + IntegerToString((int)(ChartID() % 1000000000));
}

string CenterManifestField(const string suffix)
{
   return g_centerManifestKey + suffix;
}

string CenterPendingField(const string suffix)
{
   return g_centerPendingKey + suffix;
}

int BuildCenterOwnerValue()
{
   string config = CENTER_RENDER_CONTRACT_V2 + "|STYLE_SOLID|" + _Symbol + "|" + L0CenterFile + "|" + L1CenterFile + "|" +
      L2CenterFile + "|" + L3CenterFile + "|" + L4CenterFile + "|" + GenerationFile + "|" +
      IntegerToString((int)ShowL0Centers) +
      IntegerToString((int)ShowL1Centers) + IntegerToString((int)ShowL2Centers) +
      IntegerToString((int)ShowL3Centers) + IntegerToString((int)ShowL4Centers) + "|" +
      IntegerToString((int)L0CenterColor) + "|" + IntegerToString((int)L1CenterColor) + "|" +
      IntegerToString((int)L2CenterColor) + "|" + IntegerToString((int)L3CenterColor) + "|" +
      IntegerToString((int)L4CenterColor) + "|" + IntegerToString(CenterDisplayCount) + "|" +
      (ShowCenterLabels ? "1" : "0") + (FillCenters ? "1" : "0") +
      (RequireGenerationConsistency ? "1" : "0");
   return ChanSimpleTextChecksum(config);
}

bool CenterCanReuseAcrossChartPeriods()
{
   string templates[6];
   templates[0] = L0CenterFile; templates[1] = L1CenterFile; templates[2] = L2CenterFile;
   templates[3] = L3CenterFile; templates[4] = L4CenterFile; templates[5] = GenerationFile;
   for(int index = 0; index < 6; index++)
      if(StringFind(templates[index], "{LEVEL}") >= 0 || StringFind(templates[index], "{PERIOD}") >= 0 ||
         StringFind(templates[index], "{SIGNAL_LEVEL}") >= 0)
         return false;
   return true;
}

string CenterRetryReason(const string stage)
{
   return stage + " generation=" + g_centerGeneration;
}

bool CenterUtf8BytesValid(const uchar &bytes[], const int start, const int count,
                          const bool allowTrailingPartial)
{
   int end = start + count;
   int index = start;
   while(index < end)
   {
      int first = (int)bytes[index];
      if(first < 0x80)
      {
         if(first == 0)
            return false;
         index++;
         continue;
      }
      int needed = 0;
      if(first >= 0xC2 && first <= 0xDF) needed = 1;
      else if(first >= 0xE0 && first <= 0xEF) needed = 2;
      else if(first >= 0xF0 && first <= 0xF4) needed = 3;
      else return false;
      if(index + needed >= end)
         return allowTrailingPartial;
      int second = (int)bytes[index + 1];
      if(second < 0x80 || second > 0xBF)
         return false;
      if(first == 0xE0 && second < 0xA0) return false;
      if(first == 0xED && second > 0x9F) return false;
      if(first == 0xF0 && second < 0x90) return false;
      if(first == 0xF4 && second > 0x8F) return false;
      for(int offset = 2; offset <= needed; offset++)
      {
         int next = (int)bytes[index + offset];
         if(next < 0x80 || next > 0xBF)
            return false;
      }
      index += needed + 1;
   }
   return true;
}

bool CenterReadUtf8JsonFast(const string fileName, const int maxBytes,
                            const bool prefixOnly, string &text)
{
   text = "";
   int handle = FileOpen(fileName, FILE_READ | FILE_BIN | FILE_SHARE_READ | FILE_SHARE_WRITE);
   if(handle == INVALID_HANDLE)
      return false;
   long rawSize = (long)FileSize(handle);
   if(rawSize <= 0 || rawSize > 2147483647 || (prefixOnly && maxBytes <= 0))
   {
      FileClose(handle);
      return false;
   }
   int requested = prefixOnly ? MathMin((int)rawSize, maxBytes) : (int)rawSize;
   uchar bytes[];
   if(requested <= 0 || ArrayResize(bytes, requested) != requested)
   {
      FileClose(handle);
      return false;
   }
   uint bytesRead = FileReadArray(handle, bytes, 0, requested);
   FileClose(handle);
   if((int)bytesRead != requested)
      return false;

   if(requested >= 2 &&
      (((int)bytes[0] == 0xFF && (int)bytes[1] == 0xFE) ||
       ((int)bytes[0] == 0xFE && (int)bytes[1] == 0xFF)))
      return false;
   int start = requested >= 3 && (int)bytes[0] == 0xEF &&
      (int)bytes[1] == 0xBB && (int)bytes[2] == 0xBF ? 3 : 0;
   int firstJson = start;
   while(firstJson < requested &&
      ((int)bytes[firstJson] == 9 || (int)bytes[firstJson] == 10 ||
       (int)bytes[firstJson] == 13 || (int)bytes[firstJson] == 32))
      firstJson++;
   if(firstJson >= requested ||
      ((int)bytes[firstJson] != 0x7B && (int)bytes[firstJson] != 0x5B))
      return false;

   bool asciiOnly = true;
   for(int index = start; index < requested; index++)
   {
      int value = (int)bytes[index];
      if(value == 0)
         return false;
      if(value >= 0x80)
         asciiOnly = false;
   }
   if(!asciiOnly && !CenterUtf8BytesValid(bytes, start, requested - start, prefixOnly))
      return false;
   if(!prefixOnly)
   {
      int lastJson = requested - 1;
      while(lastJson >= start &&
         ((int)bytes[lastJson] == 9 || (int)bytes[lastJson] == 10 ||
          (int)bytes[lastJson] == 13 || (int)bytes[lastJson] == 32))
         lastJson--;
      if(lastJson < start ||
         ((int)bytes[lastJson] != 0x7D && (int)bytes[lastJson] != 0x5D))
         return false;
   }
   text = CharArrayToString(bytes, start, requested - start, CP_UTF8);
   return StringLen(text) > 0 && StringFind(text, ":") >= 0;
}

bool CenterReadFilePrefix(const string fileName, const int maxBytes, string &text)
{
   if(CenterReadUtf8JsonFast(fileName, maxBytes, true, text))
      return true;
   return ChanReadFilePrefix(fileName, maxBytes, text);
}

bool CenterReadFileText(const string fileName, string &text)
{
   if(CenterReadUtf8JsonFast(fileName, 0, false, text))
      return true;
   return ChanReadFileText(fileName, text);
}

void WarnCenterGeneration(string reason)
{
   datetime now = TimeCurrent();
   if(g_lastGenerationWarning == 0 || now - g_lastGenerationWarning >= 5)
   {
      PrintFormat("[SIDE_PATH_CENTER_RUNTIME] GENERATION_WAIT symbol=%s reason=%s", _Symbol, reason);
      g_lastGenerationWarning = now;
   }
}

string ProbeCenterRevision(string templateName)
{
   string json = "";
   string fileName = ChanResolveFallbackJsonFileName(ChanResolveTemplateFileName(templateName));
   if(CenterReadFilePrefix(fileName, 512, json))
   {
      string revision = ChanGetJsonValue(json, "revision");
      if(revision != "")
         return revision;
   }
   if(!CenterReadFileText(fileName, json))
      return "";
   return ChanGetJsonValue(json, "revision");
}

string ExtractJsonObjectByKey(string json, string key)
{
   string keyPattern = "\"" + key + "\"";
   int keyPos = StringFind(json, keyPattern);
   if(keyPos < 0) return "";
   int openPos = StringFind(json, "{", keyPos + StringLen(keyPattern));
   if(openPos < 0) return "";
   int closePos = ChanFindMatchingJsonChar(json, openPos, 123, 125);
   if(closePos < 0) return "";
   return StringSubstr(json, openPos + 1, closePos - openPos - 1);
}

bool PrepareCenterGeneration()
{
   // Compatibility wrapper: the state machine performs this read as one
   // bounded generation work unit rather than probing all five files here.
   return true;
}

void CenterLoadOwner()
{
   g_centerOwnerLoaded = false;
   g_centerStoredOwnerValue = 0;
   if(StringLen(g_centerOwnerKey) > 0 && GlobalVariableCheck(g_centerOwnerKey))
   {
      g_centerStoredOwnerValue = (int)GlobalVariableGet(g_centerOwnerKey);
      g_centerOwnerLoaded = true;
   }
}

bool CenterOwnerMatches()
{
   return g_centerOwnerLoaded && g_centerStoredOwnerValue == g_centerOwnerValue;
}

void CenterClearOwner()
{
   if(StringLen(g_centerOwnerKey) > 0 && GlobalVariableCheck(g_centerOwnerKey))
      GlobalVariableDel(g_centerOwnerKey);
   g_centerOwnerLoaded = false;
   g_centerStoredOwnerValue = 0;
}

void CenterPersistOwner()
{
   if(StringLen(g_centerOwnerKey) == 0)
      return;
   GlobalVariableSet(g_centerOwnerKey, (double)g_centerOwnerValue);
   g_centerStoredOwnerValue = g_centerOwnerValue;
   g_centerOwnerLoaded = true;
}

void CenterLoadGate()
{
   g_centerLastCompletedAt = 0;
   if(StringLen(g_centerGateKey) > 0 && GlobalVariableCheck(g_centerGateKey))
      g_centerLastCompletedAt = (datetime)GlobalVariableGet(g_centerGateKey);
}

void CenterClearGate()
{
   if(StringLen(g_centerGateKey) > 0 && GlobalVariableCheck(g_centerGateKey))
      GlobalVariableDel(g_centerGateKey);
   g_centerLastCompletedAt = 0;
}

bool CenterPersistGate()
{
   if(StringLen(g_centerGateKey) == 0 || g_centerLastCompletedAt <= 0)
      return false;
   return GlobalVariableSet(g_centerGateKey, (double)g_centerLastCompletedAt) != 0;
}

void CenterResetManifestMemory()
{
   g_centerManifestLoaded = false;
   g_centerManifestCommit = false;
   g_centerCommittedGeneration = 0;
   for(int level = 0; level < 5; level++)
   {
      g_centerCommittedCount[level] = 0;
      g_centerCommittedRevision[level] = 0;
      g_centerEnabled[level] = CenterLevelEnabled(level);
   }
}

void CenterClearManifest()
{
   if(StringLen(g_centerManifestKey) > 0)
   {
      if(GlobalVariableCheck(CenterManifestField("_M"))) GlobalVariableDel(CenterManifestField("_M"));
      if(GlobalVariableCheck(CenterManifestField("_A"))) GlobalVariableDel(CenterManifestField("_A"));
      if(GlobalVariableCheck(CenterManifestField("_G"))) GlobalVariableDel(CenterManifestField("_G"));
      if(GlobalVariableCheck(CenterManifestField("_D"))) GlobalVariableDel(CenterManifestField("_D"));
      if(GlobalVariableCheck(CenterManifestField("_B"))) GlobalVariableDel(CenterManifestField("_B"));
      for(int level = 0; level < 5; level++)
      {
         string index = IntegerToString(level);
         if(GlobalVariableCheck(CenterManifestField("_E" + index))) GlobalVariableDel(CenterManifestField("_E" + index));
         if(GlobalVariableCheck(CenterManifestField("_C" + index))) GlobalVariableDel(CenterManifestField("_C" + index));
         if(GlobalVariableCheck(CenterManifestField("_R" + index))) GlobalVariableDel(CenterManifestField("_R" + index));
      }
   }
   CenterResetManifestMemory();
}

bool LoadCenterManifest()
{
   CenterResetManifestMemory();
   if(StringLen(g_centerManifestKey) == 0 || !GlobalVariableCheck(CenterManifestField("_M")))
      return false;
   if(GlobalVariableGet(CenterManifestField("_M")) < 0.5 || !GlobalVariableCheck(CenterManifestField("_A")) ||
      !GlobalVariableCheck(CenterManifestField("_G")))
      return false;
   int bank = (int)GlobalVariableGet(CenterManifestField("_A"));
   if(bank != 0 && bank != 1)
      return false;
   g_centerActiveBank = bank == 0 ? CENTER_BANK_A : CENTER_BANK_B;
   g_centerStagingBank = g_centerActiveBank == CENTER_BANK_A ? CENTER_BANK_B : CENTER_BANK_A;
   g_centerCommittedGeneration = (int)GlobalVariableGet(CenterManifestField("_G"));
   for(int level = 0; level < 5; level++)
   {
      string index = IntegerToString(level);
      if(!GlobalVariableCheck(CenterManifestField("_E" + index)) ||
         !GlobalVariableCheck(CenterManifestField("_C" + index)) ||
         !GlobalVariableCheck(CenterManifestField("_R" + index)))
         return false;
      g_centerEnabled[level] = GlobalVariableGet(CenterManifestField("_E" + index)) >= 0.5;
      g_centerCommittedCount[level] = (int)GlobalVariableGet(CenterManifestField("_C" + index));
      g_centerOldCount[level] = g_centerCommittedCount[level];
      g_centerCommittedRevision[level] = (int)GlobalVariableGet(CenterManifestField("_R" + index));
      if(g_centerCommittedCount[level] < 0)
         return false;
   }
   g_centerManifestLoaded = true;
   g_centerManifestCommit = true;
   return true;
}

bool CenterRestoreManifestBackup()
{
   if(!g_centerManifestBackupValid)
      return false;
   // Keep the durable marker invalid while restoring every field.  A crash
   // or failed field write must never leave _M=1 over a mixed generation.
   if(GlobalVariableSet(CenterManifestField("_M"), 0.0) == 0)
      return false;
   g_centerManifestCommit = false;
   int bank = g_centerManifestBackupBank == CENTER_BANK_A ? 0 : 1;
   if(GlobalVariableSet(CenterManifestField("_A"), (double)bank) == 0 ||
      GlobalVariableSet(CenterManifestField("_G"), (double)g_centerManifestBackupGeneration) == 0 ||
      GlobalVariableSet(CenterManifestField("_D"), (double)(g_centerManifestBackupLabels ? 1 : 0)) == 0)
      return false;
   for(int level = 0; level < 5; level++)
   {
      string index = IntegerToString(level);
      if(GlobalVariableSet(CenterManifestField("_E" + index), (double)(g_centerManifestBackupEnabled[level] ? 1 : 0)) == 0 ||
         GlobalVariableSet(CenterManifestField("_C" + index), (double)g_centerManifestBackupCount[level]) == 0 ||
         GlobalVariableSet(CenterManifestField("_R" + index), (double)g_centerManifestBackupRevision[level]) == 0)
         return false;
   }
   if(g_centerManifestBackupGate > 0)
   {
      if(StringLen(g_centerGateKey) == 0 || GlobalVariableSet(g_centerGateKey, (double)g_centerManifestBackupGate) == 0)
         return false;
   }
   else if(StringLen(g_centerGateKey) > 0 && GlobalVariableCheck(g_centerGateKey) &&
           !GlobalVariableDel(g_centerGateKey))
      return false;
   // Commit marker is the final durable write in the restore transaction.
   if(GlobalVariableSet(CenterManifestField("_M"), 1.0) == 0)
      return false;
   g_centerManifestCommit = true;
   g_centerManifestLoaded = true;
   g_centerActiveBank = g_centerManifestBackupBank;
   g_centerStagingBank = g_centerActiveBank == CENTER_BANK_A ? CENTER_BANK_B : CENTER_BANK_A;
   for(int level = 0; level < 5; level++)
   {
      g_centerEnabled[level] = g_centerManifestBackupEnabled[level];
      g_centerCommittedCount[level] = g_centerManifestBackupCount[level];
      g_centerOldCount[level] = g_centerManifestBackupCount[level];
      g_centerCommittedRevision[level] = g_centerManifestBackupRevision[level];
   }
   g_centerLastCompletedAt = g_centerManifestBackupGate;
   return true;
}

bool CenterManifestIsCommitted()
{
   return g_centerManifestCommit;
}

bool CommitCenterManifest()
{
   if(StringLen(g_centerManifestKey) == 0 || StringLen(g_centerGeneration) == 0)
      return false;
   string targetBank = StringLen(g_centerPendingTargetBank) > 0 ? g_centerPendingTargetBank : g_centerStagingBank;
   int bank = targetBank == CENTER_BANK_A ? 0 : targetBank == CENTER_BANK_B ? 1 : -1;
   if(bank < 0)
      return false;
   g_centerManifestBackupValid = g_centerManifestLoaded && CenterManifestIsCommitted();
   if(g_centerManifestBackupValid)
   {
      g_centerManifestBackupBank = g_centerActiveBank;
      g_centerManifestBackupGeneration = g_centerCommittedGeneration;
      g_centerManifestBackupLabels = ShowCenterLabels;
      g_centerManifestBackupGate = g_centerLastCompletedAt;
      for(int level = 0; level < 5; level++)
      {
         g_centerManifestBackupEnabled[level] = g_centerEnabled[level];
         g_centerManifestBackupCount[level] = g_centerCommittedCount[level];
         g_centerManifestBackupRevision[level] = g_centerCommittedRevision[level];
      }
   }
   // Invalidate the marker before writing fields.  A marker is written last only
   // after every field has acknowledged success.
   if(GlobalVariableCheck(CenterManifestField("_M")) && !GlobalVariableDel(CenterManifestField("_M")))
   {
      if(!CenterRestoreManifestBackup())
      {
         CenterClearManifest();
         CenterClearGate();
         CenterClearOwner();
      }
      return false;
   }
   if(GlobalVariableSet(CenterManifestField("_M"), 0.0) == 0)
   {
      if(!CenterRestoreManifestBackup())
      {
         CenterClearManifest();
         CenterClearGate();
         CenterClearOwner();
      }
      return false;
   }
   g_centerManifestCommit = false;
   int generationChecksum = ChanSimpleTextChecksum(g_centerGeneration);
   if(GlobalVariableSet(CenterManifestField("_A"), (double)bank) == 0 ||
      GlobalVariableSet(CenterManifestField("_G"), (double)generationChecksum) == 0 ||
      GlobalVariableSet(CenterManifestField("_D"), (double)(ShowCenterLabels ? 1 : 0)) == 0)
   {
      if(!CenterRestoreManifestBackup())
      {
         CenterClearManifest();
         CenterClearGate();
         CenterClearOwner();
      }
      return false;
   }
   int revisions[5];
   for(int level = 0; level < 5; level++)
   {
      revisions[level] = ChanSimpleTextChecksum(g_centerProbeRevision[level]);
      string index = IntegerToString(level);
      if(GlobalVariableSet(CenterManifestField("_E" + index), (double)(g_centerEnabled[level] ? 1 : 0)) == 0 ||
         GlobalVariableSet(CenterManifestField("_C" + index), (double)g_centerStagedCount[level]) == 0 ||
         GlobalVariableSet(CenterManifestField("_R" + index), (double)revisions[level]) == 0)
      {
         if(!CenterRestoreManifestBackup())
         {
            CenterClearManifest();
            CenterClearGate();
            CenterClearOwner();
         }
         return false;
      }
   }
   // Commit marker is intentionally the final durable write.
   if(GlobalVariableSet(CenterManifestField("_M"), 1.0) == 0)
   {
      if(!CenterRestoreManifestBackup())
      {
         CenterClearManifest();
         CenterClearGate();
         CenterClearOwner();
      }
      return false;
   }
   g_centerCommittedGeneration = generationChecksum;
   for(int level = 0; level < 5; level++)
   {
      g_centerCommittedCount[level] = g_centerStagedCount[level];
      g_centerCommittedRevision[level] = revisions[level];
   }
   g_centerManifestCommit = true;
   g_centerManifestLoaded = true;
   return true;
}

void CenterClearPending()
{
   if(StringLen(g_centerPendingKey) > 0 && GlobalVariableCheck(CenterPendingField("_M")))
      GlobalVariableDel(CenterPendingField("_M"));
   for(int level = 0; level < 5; level++)
   {
      string index = IntegerToString(level);
      if(GlobalVariableCheck(CenterPendingField("_C" + index))) GlobalVariableDel(CenterPendingField("_C" + index));
      if(GlobalVariableCheck(CenterPendingField("_O" + index))) GlobalVariableDel(CenterPendingField("_O" + index));
   }
   if(GlobalVariableCheck(CenterPendingField("_T"))) GlobalVariableDel(CenterPendingField("_T"));
   if(GlobalVariableCheck(CenterPendingField("_P"))) GlobalVariableDel(CenterPendingField("_P"));
   if(GlobalVariableCheck(CenterPendingField("_L"))) GlobalVariableDel(CenterPendingField("_L"));
   if(GlobalVariableCheck(CenterPendingField("_S"))) GlobalVariableDel(CenterPendingField("_S"));
   g_centerPending = false;
   g_centerPendingBackupValid = false;
   g_centerPendingTargetBank = "";
   g_centerPendingPhase = CENTER_PHASE_BUILD;
}

void CenterRestorePendingBackup()
{
   if(!g_centerPendingBackupValid)
      return;
   if(GlobalVariableSet(CenterPendingField("_T"), (double)g_centerPendingBackupTarget) == 0 ||
      GlobalVariableSet(CenterPendingField("_P"), (double)g_centerPendingBackupPhase) == 0 ||
      GlobalVariableSet(CenterPendingField("_L"), (double)g_centerPendingBackupLevel) == 0 ||
      GlobalVariableSet(CenterPendingField("_S"), (double)g_centerPendingBackupCursor) == 0)
      return;
   for(int level = 0; level < 5; level++)
      if(GlobalVariableSet(CenterPendingField("_C" + IntegerToString(level)), (double)g_centerPendingBackupCount[level]) == 0 ||
         GlobalVariableSet(CenterPendingField("_O" + IntegerToString(level)), (double)g_centerPendingBackupOldCount[level]) == 0)
         return;
   GlobalVariableSet(CenterPendingField("_M"), 1.0);
}

bool CenterPersistPending()
{
   if(StringLen(g_centerPendingKey) == 0 || StringLen(g_centerPendingTargetBank) == 0)
      return false;
   int target = g_centerPendingTargetBank == CENTER_BANK_A ? 0 : g_centerPendingTargetBank == CENTER_BANK_B ? 1 : -1;
   if(target < 0)
      return false;
   g_centerPendingBackupValid = GlobalVariableCheck(CenterPendingField("_M")) &&
      GlobalVariableGet(CenterPendingField("_M")) >= 0.5;
   if(g_centerPendingBackupValid)
   {
      g_centerPendingBackupTarget = GlobalVariableCheck(CenterPendingField("_T")) ?
         (int)GlobalVariableGet(CenterPendingField("_T")) : target;
      g_centerPendingBackupPhase = GlobalVariableCheck(CenterPendingField("_P")) ?
         (int)GlobalVariableGet(CenterPendingField("_P")) : CENTER_PHASE_BUILD;
      g_centerPendingBackupLevel = GlobalVariableCheck(CenterPendingField("_L")) ?
         (int)GlobalVariableGet(CenterPendingField("_L")) : 0;
      g_centerPendingBackupCursor = GlobalVariableCheck(CenterPendingField("_S")) ?
         (int)GlobalVariableGet(CenterPendingField("_S")) : 0;
      for(int level = 0; level < 5; level++)
      {
         g_centerPendingBackupCount[level] = GlobalVariableCheck(CenterPendingField("_C" + IntegerToString(level))) ?
            (int)GlobalVariableGet(CenterPendingField("_C" + IntegerToString(level))) : 0;
         g_centerPendingBackupOldCount[level] = GlobalVariableCheck(CenterPendingField("_O" + IntegerToString(level))) ?
            (int)GlobalVariableGet(CenterPendingField("_O" + IntegerToString(level))) : 0;
      }
   }
   if(GlobalVariableCheck(CenterPendingField("_M")) && !GlobalVariableDel(CenterPendingField("_M")))
   {
      CenterRestorePendingBackup();
      return false;
   }
   if(GlobalVariableSet(CenterPendingField("_M"), 0.0) == 0 ||
      GlobalVariableSet(CenterPendingField("_T"), (double)target) == 0 ||
      GlobalVariableSet(CenterPendingField("_P"), (double)g_centerPendingPhase) == 0 ||
      GlobalVariableSet(CenterPendingField("_L"), (double)g_centerStageLevel) == 0 ||
      GlobalVariableSet(CenterPendingField("_S"), (double)g_centerSwapCursor) == 0)
   {
      CenterRestorePendingBackup();
      return false;
   }
   for(int level = 0; level < 5; level++)
      if(GlobalVariableSet(CenterPendingField("_C" + IntegerToString(level)), (double)g_centerStagedCount[level]) == 0 ||
         GlobalVariableSet(CenterPendingField("_O" + IntegerToString(level)), (double)g_centerOldCount[level]) == 0)
      {
         CenterRestorePendingBackup();
         return false;
      }
   if(GlobalVariableSet(CenterPendingField("_M"), 1.0) == 0)
   {
      CenterRestorePendingBackup();
      return false;
   }
   g_centerPending = true;
   g_centerPendingBackupValid = false;
   return true;
}

bool CenterLoadPending()
{
   g_centerPending = StringLen(g_centerPendingKey) > 0 && GlobalVariableCheck(CenterPendingField("_M")) &&
      GlobalVariableGet(CenterPendingField("_M")) >= 0.5;
   if(!g_centerPending)
      return false;
   int target = GlobalVariableCheck(CenterPendingField("_T")) ? (int)GlobalVariableGet(CenterPendingField("_T")) : -1;
   g_centerPendingTargetBank = target == 0 ? CENTER_BANK_A : target == 1 ? CENTER_BANK_B : "";
   g_centerPendingPhase = GlobalVariableCheck(CenterPendingField("_P")) ?
      (int)GlobalVariableGet(CenterPendingField("_P")) : CENTER_PHASE_BUILD;
   g_centerStageLevel = GlobalVariableCheck(CenterPendingField("_L")) ?
      (int)GlobalVariableGet(CenterPendingField("_L")) : 0;
   g_centerSwapCursor = GlobalVariableCheck(CenterPendingField("_S")) ?
      (int)GlobalVariableGet(CenterPendingField("_S")) : 0;
   for(int level = 0; level < 5; level++)
   {
      string index = IntegerToString(level);
      g_centerStagedCount[level] = GlobalVariableCheck(CenterPendingField("_C" + index)) ?
         (int)GlobalVariableGet(CenterPendingField("_C" + index)) : 0;
      g_centerOldCount[level] = GlobalVariableCheck(CenterPendingField("_O" + index)) ?
         (int)GlobalVariableGet(CenterPendingField("_O" + index)) : g_centerOldCount[level];
   }
   return StringLen(g_centerPendingTargetBank) > 0;
}

bool CenterDue()
{
   int interval = EffectiveCenterRefreshSeconds();
   if(interval <= 0)
      return g_centerLastCompletedAt <= 0;
   return g_centerLastCompletedAt <= 0 || CenterClockNow() - g_centerLastCompletedAt >= interval;
}

int CenterNextWakeSeconds()
{
   if(g_centerNextRetryAt > 0 && CenterClockNow() < g_centerNextRetryAt)
   {
      long retryRemaining = (long)g_centerNextRetryAt - (long)CenterClockNow();
      if(retryRemaining < 1) retryRemaining = 1;
      if(retryRemaining > 1800) retryRemaining = 1800;
      return (int)retryRemaining;
   }
   int interval = EffectiveCenterRefreshSeconds();
   if(interval <= 0)
      return CenterDue() ? 1 : 0;
   long remaining = (long)interval - (long)(CenterClockNow() - g_centerLastCompletedAt);
   if(remaining < 1) remaining = 1;
   if(remaining > 1800) remaining = 1800;
   return (int)remaining;
}

bool CenterStopTimer()
{
   if(g_centerTimerMode != 0)
      EventKillTimer();
   g_centerTimerMode = 0;
   g_centerTimerSeconds = 0;
   return true;
}

bool CenterRestorePreviousTimer(const int previousMode, const int previousSeconds)
{
   bool restored = false;
   if(previousMode == 1)
      restored = EventSetMillisecondTimer(CENTER_WORK_TIMER_MS);
   else if((previousMode == 2 || previousMode == 3) && previousSeconds > 0)
      restored = EventSetTimer(previousSeconds);
   if(!restored)
      return false;
   g_centerTimerMode = previousMode;
   g_centerTimerSeconds = previousMode == 1 ? 0 : previousSeconds;
   return true;
}

bool CenterArmSecondTimer(const int seconds)
{
   if(seconds <= 0)
      return CenterStopTimer();
   if(g_centerTimerMode == 2 && g_centerTimerSeconds == seconds)
      return true;
   int previousMode = g_centerTimerMode;
   int previousSeconds = g_centerTimerSeconds;
   CenterStopTimer();
   if(!EventSetTimer(seconds))
   {
      PrintFormat("[SIDE_PATH_CENTER_RUNTIME] TIMER_ARM_FAILED symbol=%s seconds=%d",
                  _Symbol, seconds);
      if(seconds != 1 && EventSetTimer(1))
      {
         g_centerTimerMode = 2;
         g_centerTimerSeconds = 1;
         PrintFormat("[SIDE_PATH_CENTER_RUNTIME] TIMER_FALLBACK symbol=%s mode=seconds seconds=1 requested=%d",
                     _Symbol, seconds);
         return true;
      }
      if(CenterRestorePreviousTimer(previousMode, previousSeconds))
      {
         PrintFormat("[SIDE_PATH_CENTER_RUNTIME] TIMER_FALLBACK symbol=%s mode=restore previous=%d seconds=%d",
                     _Symbol, previousMode, previousSeconds);
         return true;
      }
      PrintFormat("[SIDE_PATH_CENTER_RUNTIME] TIMER_FALLBACK_FAILED symbol=%s requested_seconds=%d",
                  _Symbol, seconds);
      return false;
   }
   g_centerTimerMode = 2;
   g_centerTimerSeconds = seconds;
   return true;
}

bool CenterArmWorkTimer()
{
   if(g_centerTimerMode == 1 || g_centerTimerMode == 3)
      return true;
   int previousMode = g_centerTimerMode;
   int previousSeconds = g_centerTimerSeconds;
   CenterStopTimer();
   if(!EventSetMillisecondTimer(CENTER_WORK_TIMER_MS))
   {
      PrintFormat("[SIDE_PATH_CENTER_RUNTIME] TIMER_ARM_FAILED symbol=%s milliseconds=%d",
                  _Symbol, CENTER_WORK_TIMER_MS);
      if(EventSetTimer(1))
      {
         g_centerTimerMode = 3;
         g_centerTimerSeconds = 1;
         PrintFormat("[SIDE_PATH_CENTER_RUNTIME] TIMER_FALLBACK symbol=%s mode=seconds seconds=1 requested_milliseconds=%d",
                     _Symbol, CENTER_WORK_TIMER_MS);
         return true;
      }
      if(CenterRestorePreviousTimer(previousMode, previousSeconds))
      {
         PrintFormat("[SIDE_PATH_CENTER_RUNTIME] TIMER_FALLBACK symbol=%s mode=restore previous=%d seconds=%d",
                     _Symbol, previousMode, previousSeconds);
         return true;
      }
      PrintFormat("[SIDE_PATH_CENTER_RUNTIME] TIMER_FALLBACK_FAILED symbol=%s requested_milliseconds=%d",
                  _Symbol, CENTER_WORK_TIMER_MS);
      return false;
   }
   g_centerTimerMode = 1;
   g_centerTimerSeconds = 0;
   return true;
}

void CenterScheduleNextWake()
{
   if(g_centerState == CENTER_STATE_IDLE)
      g_centerStartupTiming = false;
   if(g_centerNextRetryAt <= 0 || CenterClockNow() >= g_centerNextRetryAt)
   {
      if(g_centerState != CENTER_STATE_IDLE)
      {
         CenterArmWorkTimer();
         return;
      }
   }
   int seconds = CenterNextWakeSeconds();
   if(seconds <= 0)
   {
      CenterStopTimer();
      return;
   }
   CenterArmSecondTimer(seconds);
}

bool CenterDigits(const string text)
{
   if(StringLen(text) == 0)
      return false;
   for(int index = 0; index < StringLen(text); index++)
   {
      int ch = StringGetCharacter(text, index);
      if(ch < 48 || ch > 57)
         return false;
   }
   return true;
}

bool IsOwnedCenterBankObject(const string name, const string bankFilter = "")
{
   int marker = StringFind(name, "_sidepath_center_");
   if(marker < 0)
      return false;
   string tail = StringSubstr(name, marker + StringLen("_sidepath_center_"));
   if(StringLen(bankFilter) > 0 && StringFind(tail, bankFilter + "_") != 0)
      return false;
   if(StringFind(tail, CENTER_BANK_A + "_") != 0 && StringFind(tail, CENTER_BANK_B + "_") != 0)
      return false;
   string body = StringSubstr(tail, 2);
   if(StringFind(body, "L0_rect_") != 0 && StringFind(body, "L1_rect_") != 0 &&
      StringFind(body, "L2_rect_") != 0 && StringFind(body, "L3_rect_") != 0 &&
      StringFind(body, "L4_rect_") != 0 && StringFind(body, "L0_label_") != 0 &&
      StringFind(body, "L1_label_") != 0 && StringFind(body, "L2_label_") != 0 &&
      StringFind(body, "L3_label_") != 0 && StringFind(body, "L4_label_") != 0)
      return false;
   int split = StringFind(body, "_");
   if(split < 0)
      return false;
   string suffix = StringSubstr(body, split + 1);
   int second = StringFind(suffix, "_");
   if(second >= 0)
      suffix = StringSubstr(suffix, second + 1);
   return CenterDigits(suffix);
}

bool IsOwnedCenterLegacyObject(const string name)
{
   int marker = StringFind(name, "_sidepath_center_");
   if(marker < 0)
      return false;
   string tail = StringSubstr(name, marker + StringLen("_sidepath_center_"));
   if(StringFind(tail, "L0_rect_") != 0 && StringFind(tail, "L1_rect_") != 0 &&
      StringFind(tail, "L2_rect_") != 0 && StringFind(tail, "L3_rect_") != 0 &&
      StringFind(tail, "L4_rect_") != 0 && StringFind(tail, "L0_label_") != 0 &&
      StringFind(tail, "L1_label_") != 0 && StringFind(tail, "L2_label_") != 0 &&
      StringFind(tail, "L3_label_") != 0 && StringFind(tail, "L4_label_") != 0)
      return false;
   int split = StringFind(tail, "_");
   if(split < 0)
      return false;
   return CenterDigits(StringSubstr(tail, StringFind(tail, "_", split + 1) + 1));
}

bool IsOwnedCenterMetaName(const string name)
{
   return StringFind(name, "__DrawChanSidepathCenters_META__") == 0;
}

bool IsOwnedCenterMetaForBank(const string name, const string bank)
{
   if(!IsOwnedCenterMetaName(name))
      return false;
   int marker = StringFind(name, "_sidepath_center_");
   if(marker < 0)
      return false;
   string tail = StringSubstr(name, marker + StringLen("_sidepath_center_"));
   return StringFind(tail, bank + "_") == 0;
}

bool IsOwnedCenterName(const string name, const string bankFilter = "")
{
   return IsOwnedCenterBankObject(name, bankFilter) || IsOwnedCenterLegacyObject(name) || IsOwnedCenterMetaName(name);
}

bool CenterSetVisibility(const string name, const bool visible)
{
   if(ObjectFind(0, name) < 0)
      return false;
   long timeframes = visible ? OBJ_ALL_PERIODS : OBJ_NO_PERIODS;
   if(ObjectGetInteger(0, name, OBJPROP_TIMEFRAMES) == timeframes)
      return true;
   return ObjectSetInteger(0, name, OBJPROP_TIMEFRAMES, timeframes) &&
      ObjectGetInteger(0, name, OBJPROP_TIMEFRAMES) == timeframes;
}

bool CenterSetSolidStyle(const string name)
{
   if(ObjectFind(0, name) < 0)
      return false;
   if(ObjectGetInteger(0, name, OBJPROP_STYLE) == STYLE_SOLID)
      return true;
   if(!ObjectSetInteger(0, name, OBJPROP_STYLE, STYLE_SOLID))
      return false;
   return ObjectGetInteger(0, name, OBJPROP_STYLE) == STYLE_SOLID;
}

ENUM_CENTER_REACTIVATE_RESULT CenterReactivateObject(const string name, const int expectedType)
{
   if(ObjectFind(0, name) < 0 || ObjectGetInteger(0, name, OBJPROP_TYPE) != expectedType)
      return CENTER_REACTIVATE_STRUCTURE;
   if(!CenterSetSolidStyle(name))
      return CENTER_REACTIVATE_VISIBILITY;
   if(!CenterSetVisibility(name, true))
      return CENTER_REACTIVATE_VISIBILITY;
   if(ObjectGetInteger(0, name, OBJPROP_TIMEFRAMES) != OBJ_ALL_PERIODS)
      return CENTER_REACTIVATE_VISIBILITY;
   return CENTER_REACTIVATE_OK;
}

int CenterRestoreCommittedVisibility()
{
   // Visit only the manifest window.  Restore all surviving objects before any
   // timer recovery, including an interrupted BUILD.  Do not stop at one missing
   // rectangle and leave the other levels hidden; no objects are created here.
   int result = CENTER_REACTIVATE_OK;
   for(int level = 0; level < 5; level++)
   {
      int count = g_centerEnabled[level] ? g_centerCommittedCount[level] : 0;
      string prefix = CenterBankPrefix(g_centerActiveBank, "L" + IntegerToString(level));
      for(int index = 0; index < count; index++)
      {
         string suffix = IntegerToString(index);
         int rectResult = (int)CenterReactivateObject(prefix + "rect_" + suffix, OBJ_RECTANGLE);
         int labelResult = ShowCenterLabels ?
            (int)CenterReactivateObject(prefix + "label_" + suffix, OBJ_TEXT) : CENTER_REACTIVATE_OK;
         if(rectResult == CENTER_REACTIVATE_STRUCTURE || labelResult == CENTER_REACTIVATE_STRUCTURE)
            result = CENTER_REACTIVATE_STRUCTURE;
         else if(result == CENTER_REACTIVATE_OK &&
                 (rectResult != CENTER_REACTIVATE_OK || labelResult != CENTER_REACTIVATE_OK))
            result = CENTER_REACTIVATE_VISIBILITY;
      }
   }
   return result;
}

int CenterReactivateWork()
{
   int ops = 0;
   while(g_centerReactivateLevel < 5 && ops < 20)
   {
      int level = g_centerReactivateLevel;
      int count = g_centerEnabled[level] ? g_centerCommittedCount[level] : 0;
      if(g_centerReactivateIndex >= count)
      {
         g_centerReactivateLevel++;
         g_centerReactivateIndex = 0;
         continue;
      }
      string prefix = CenterBankPrefix(g_centerActiveBank, "L" + IntegerToString(level));
      string index = IntegerToString(g_centerReactivateIndex);
      ENUM_CENTER_REACTIVATE_RESULT result =
         CenterReactivateObject(prefix + "rect_" + index, OBJ_RECTANGLE);
      if(result != CENTER_REACTIVATE_OK)
         return (int)result;
      ops++;
      if(ShowCenterLabels)
      {
         if(ops >= 20)
            break;
         result = CenterReactivateObject(prefix + "label_" + index, OBJ_TEXT);
         if(result != CENTER_REACTIVATE_OK)
            return (int)result;
         ops++;
      }
      g_centerReactivateIndex++;
   }
   if(g_centerReactivateLevel < 5)
      return 0;
   return CENTER_REACTIVATE_OK;
}

// Missing objects are already hidden.  A symbol change can leave a durable
// count for an object that was removed by the chart, so absence must not
// stall the bounded hide cursor; only an existing object whose visibility
// write fails is a retryable error.
bool CenterHideIfPresent(const string name)
{
   if(ObjectFind(0, name) < 0)
      return true;
   return CenterSetVisibility(name, false);
}

bool CenterNameIsActive(const string name)
{
   return StringFind(name, "_sidepath_center_" + g_centerActiveBank + "_") >= 0;
}

bool CenterSetIntegerIfDifferent(const string name, const ENUM_OBJECT_PROPERTY_INTEGER propertyId, const long value)
{
   if(ObjectGetInteger(0, name, propertyId) == value)
      return false;
   ObjectSetInteger(0, name, propertyId, value);
   return true;
}

bool CenterSetStringIfDifferent(const string name, const ENUM_OBJECT_PROPERTY_STRING propertyId, const string value)
{
   if(ObjectGetString(0, name, propertyId) == value)
      return false;
   ObjectSetString(0, name, propertyId, value);
   return true;
}

void CenterDeleteRange(const string bank, const string level, const int count)
{
   string prefix = CenterBankPrefix(bank, level);
   for(int index = 0; index < count; index++)
   {
      string rectName = prefix + "rect_" + IntegerToString(index);
      string labelName = prefix + "label_" + IntegerToString(index);
      if(ObjectFind(0, rectName) >= 0) ObjectDelete(0, rectName);
      if(ObjectFind(0, labelName) >= 0) ObjectDelete(0, labelName);
   }
}

void CenterDeleteSlotMeta(const string bank)
{
   for(int level = 0; level < 5; level++)
   {
      string metaName = CenterSlotMetaName(bank, level);
      if(ObjectFind(0, metaName) >= 0)
         ObjectDelete(0, metaName);
   }
}

int DeleteStaleCenterObjects(string prefix, int renderedCount, bool keepLabels)
{
   // Exact range cleanup; no chart-wide scan in the render hot path.
   string bank = StringFind(prefix, "_sidepath_center_A_") >= 0 ? CENTER_BANK_A : CENTER_BANK_B;
   string level = "L0";
   for(int candidate = 0; candidate < 5; candidate++)
   {
      string token = "_" + "L" + IntegerToString(candidate) + "_";
      if(StringFind(prefix, token) >= 0) { level = "L" + IntegerToString(candidate); break; }
   }
   int deleted = 0;
   int oldCount = g_centerStagedCount[(int)StringToInteger(StringSubstr(level, 1))];
   for(int index = renderedCount; index < oldCount; index++)
   {
      string rectName = prefix + "rect_" + IntegerToString(index);
      string labelName = prefix + "label_" + IntegerToString(index);
      if(ObjectFind(0, rectName) >= 0 && ObjectDelete(0, rectName)) deleted++;
      if(ObjectFind(0, labelName) >= 0 && ObjectDelete(0, labelName)) deleted++;
   }
   return deleted;
}

void DeleteCenterLevelObjects(string level)
{
   int slot = (int)StringToInteger(StringSubstr(level, 1));
   int maxCount = (slot >= 0 && slot < 5) ?
      MathMax(g_centerOldCount[slot], MathMax(g_centerCommittedCount[slot], g_centerStagedCount[slot])) : 0;
   // Both banks are owned by this instance; use the max known range so an
   // interrupted old->new swap cannot leave stale tail objects on unload.
   CenterDeleteRange(CENTER_BANK_A, level, maxCount);
   CenterDeleteRange(CENTER_BANK_B, level, maxCount);
}

bool UpsertCenterRect(string name, datetime startTime, datetime endTime, double zd, double zg, color lineColor, bool isLiveTail)
{
   if(ObjectFind(0, name) < 0)
   {
      if(!ObjectCreate(0, name, OBJ_RECTANGLE, 0, startTime, zg, endTime, zd))
         return false;
   }
   else
   {
      if(ObjectGetInteger(0, name, OBJPROP_TIME, 0) != startTime)
         ObjectSetInteger(0, name, OBJPROP_TIME, 0, startTime);
      if(ObjectGetDouble(0, name, OBJPROP_PRICE, 0) != zg)
         ObjectSetDouble(0, name, OBJPROP_PRICE, 0, zg);
      if(ObjectGetInteger(0, name, OBJPROP_TIME, 1) != endTime)
         ObjectSetInteger(0, name, OBJPROP_TIME, 1, endTime);
      if(ObjectGetDouble(0, name, OBJPROP_PRICE, 1) != zd)
         ObjectSetDouble(0, name, OBJPROP_PRICE, 1, zd);
   }
   CenterSetIntegerIfDifferent(name, OBJPROP_COLOR, lineColor);
   CenterSetIntegerIfDifferent(name, OBJPROP_WIDTH, isLiveTail ? 2 : 1);
   if(!CenterSetSolidStyle(name))
      return false;
   CenterSetIntegerIfDifferent(name, OBJPROP_FILL, FillCenters ? 1 : 0);
   CenterSetIntegerIfDifferent(name, OBJPROP_BACK, 1);
   CenterSetIntegerIfDifferent(name, OBJPROP_SELECTABLE, 0);
   CenterSetIntegerIfDifferent(name, OBJPROP_HIDDEN, 0);
   if(!CenterSetVisibility(name, CenterNameIsActive(name)))
      return false;
   g_centerObjectOps++;
   return ObjectFind(0, name) >= 0;
}

bool UpsertCenterLabel(string name, string text, datetime anchorTime, double price, color textColor)
{
   if(ObjectFind(0, name) < 0)
   {
      if(!ObjectCreate(0, name, OBJ_TEXT, 0, anchorTime, price))
         return false;
   }
   else
   {
      if(ObjectGetInteger(0, name, OBJPROP_TIME, 0) != anchorTime)
         ObjectSetInteger(0, name, OBJPROP_TIME, 0, anchorTime);
      if(ObjectGetDouble(0, name, OBJPROP_PRICE, 0) != price)
         ObjectSetDouble(0, name, OBJPROP_PRICE, 0, price);
   }
   CenterSetStringIfDifferent(name, OBJPROP_TEXT, text);
   CenterSetIntegerIfDifferent(name, OBJPROP_COLOR, textColor);
   CenterSetIntegerIfDifferent(name, OBJPROP_FONTSIZE, 8);
   CenterSetIntegerIfDifferent(name, OBJPROP_SELECTABLE, 0);
   if(!CenterSetVisibility(name, CenterNameIsActive(name)))
      return false;
   g_centerObjectOps++;
   return ObjectFind(0, name) >= 0;
}

string CenterExpectedRevision(const int level)
{
   if(level == 0) return g_expectedL0;
   if(level == 1) return g_expectedL1;
   if(level == 2) return g_expectedL2;
   if(level == 3) return g_expectedL3;
   return g_expectedL4;
}

void CenterSetExpectedRevision(const int level, const string revision)
{
   if(level == 0) g_expectedL0 = revision;
   else if(level == 1) g_expectedL1 = revision;
   else if(level == 2) g_expectedL2 = revision;
   else if(level == 3) g_expectedL3 = revision;
   else g_expectedL4 = revision;
}

string CenterSlotMetaName(const string bank, const int level)
{
   return ChanBuildMetaObjectName("DrawChanSidepathCenters", CenterBankPrefix(bank, "L" + IntegerToString(level)),
                                  "L" + IntegerToString(level));
}

bool CenterReadGenerationMarker()
{
   if(!RequireGenerationConsistency)
   {
      g_centerGeneration = "unchecked";
      for(int level = 0; level < 5; level++)
         CenterSetExpectedRevision(level, "");
      return true;
   }
   string json = "";
   string fileName = ChanResolveTemplateFileName(GenerationFile);
   if(!CenterReadFileText(fileName, json))
      return false;
   if(ChanGetJsonValue(json, "schema_version") != "sidepath_mt5_generation_v1")
      return false;
   string revisions = ExtractJsonObjectByKey(json, "center_level_revisions");
   string generationRevision = ChanGetJsonValue(json, "revision");
   if(generationRevision == "" || revisions == "")
      return false;
   if(generationRevision == g_lastValidatedGenerationRevision)
      g_lastValidatedGenerationRevision = generationRevision;
   string expected[5];
   expected[0] = ChanGetJsonValue(revisions, "L0");
   expected[1] = ChanGetJsonValue(revisions, "L1");
   expected[2] = ChanGetJsonValue(revisions, "L2");
   expected[3] = ChanGetJsonValue(revisions, "L3");
   expected[4] = ChanGetJsonValue(revisions, "L4");
   for(int level = 0; level < 5; level++)
      if(expected[level] == "")
         return false;
   g_centerGeneration = generationRevision;
   for(int level = 0; level < 5; level++)
   {
      CenterSetExpectedRevision(level, expected[level]);
      g_centerProbeRevision[level] = expected[level];
   }
   return true;
}

bool CenterGenerationStillMatches()
{
   string before = g_centerGeneration;
   string expected[5];
   for(int level = 0; level < 5; level++)
      expected[level] = CenterExpectedRevision(level);
   if(!CenterReadGenerationMarker())
      return false;
   if(g_centerGeneration != before)
      return false;
   for(int level = 0; level < 5; level++)
      if(CenterExpectedRevision(level) != expected[level])
         return false;
   return true;
}

bool CenterProbeOneLevel(const int level)
{
   if(!g_centerEnabled[level])
   {
      g_centerProbeRevision[level] = CenterExpectedRevision(level);
      return true;
   }
   string revision = ProbeCenterRevision(CenterLevelFile(level));
   if(revision == "")
      return false;
   string expectedRevision = CenterExpectedRevision(level);
   if(RequireGenerationConsistency && expectedRevision != "" && revision != expectedRevision)
      return false;
   g_centerProbeRevision[level] = revision;
   return true;
}

bool CenterManifestMatchesCandidate()
{
   if(!g_centerManifestLoaded || g_centerCommittedGeneration != ChanSimpleTextChecksum(g_centerGeneration))
      return false;
   for(int level = 0; level < 5; level++)
   {
      if(g_centerEnabled[level] != CenterLevelEnabled(level))
         return false;
      if(g_centerCommittedRevision[level] != ChanSimpleTextChecksum(CenterExpectedRevision(level)))
         return false;
   }
   return true;
}

bool CenterCacheObjectsComplete()
{
   if(!g_centerManifestLoaded || !g_centerManifestCommit)
      return false;
   for(int level = 0; level < 5; level++)
   {
      string prefix = CenterBankPrefix(g_centerActiveBank, "L" + IntegerToString(level));
      int count = g_centerCommittedCount[level];
      if(!g_centerEnabled[level])
         count = 0;
      for(int index = 0; index < count; index++)
      {
         string rectName = prefix + "rect_" + IntegerToString(index);
         if(ObjectFind(0, rectName) < 0 || ObjectGetInteger(0, rectName, OBJPROP_TYPE) != OBJ_RECTANGLE ||
            ObjectGetInteger(0, rectName, OBJPROP_TIMEFRAMES) != OBJ_ALL_PERIODS)
            return false;
         if(ShowCenterLabels)
         {
            string labelName = prefix + "label_" + IntegerToString(index);
            if(ObjectFind(0, labelName) < 0 || ObjectGetInteger(0, labelName, OBJPROP_TYPE) != OBJ_TEXT ||
               ObjectGetInteger(0, labelName, OBJPROP_TIMEFRAMES) != OBJ_ALL_PERIODS)
               return false;
         }
      }
   }
   return true;
}

void CenterStartReadLevel(const int level)
{
   g_centerParseJson = "";
   g_centerParseInner = "";
   g_centerParseLevel = "";
   g_centerParseBank = g_centerStagingBank;
   g_centerParsePos = 0;
   g_centerParseParsed = 0;
   g_centerParseRendered = 0;
   g_centerParseStartedAt = GetTickCount();
   if(!g_centerEnabled[level])
   {
      g_centerStagedCount[level] = 0;
      return;
   }
   string fileName = ChanResolveFallbackJsonFileName(ChanResolveTemplateFileName(CenterLevelFile(level)));
   if(!CenterReadFileText(fileName, g_centerParseJson))
      return;
   if(ChanGetJsonValue(g_centerParseJson, "schema_version") != "mt5_centers_v1")
      return;
   string expectedRevision = CenterExpectedRevision(level);
   string revision = ChanGetJsonValue(g_centerParseJson, "revision");
   if(RequireGenerationConsistency && (expectedRevision == "" || revision != expectedRevision))
      return;
   string centerCountText = ChanGetJsonValue(g_centerParseJson, "center_count");
   if(centerCountText == "")
      return;
   g_centerParseTotal = (int)StringToInteger(centerCountText);
   if(g_centerParseTotal < 0)
      return;
   g_centerParseInner = ChanExtractJsonArrayByKey(g_centerParseJson, "centers");
   if(g_centerParseInner == "" && g_centerParseTotal > 0)
      return;
   // Unconfirmed centers are display previews, never formal/BSP centers.
   string previewInner = ChanExtractJsonArrayByKey(g_centerParseJson, "preview_centers");
   int previewCount = (int)StringToInteger(ChanGetJsonValue(g_centerParseJson, "preview_center_count"));
   if(previewCount < 0 || (previewCount > 0 && previewInner == ""))
      return;
   if(previewInner != "")
   {
      if(g_centerParseInner != "") g_centerParseInner += ",";
      g_centerParseInner += previewInner;
   }
   g_centerParseTotal += previewCount;
   g_centerParseSkip = CenterDisplayCount > 0 ? MathMax(0, g_centerParseTotal - CenterDisplayCount) : 0;
   g_centerParseLevel = "L" + IntegerToString(level);
}

bool CenterWriteSlotMeta(const int level)
{
   string metaName = CenterSlotMetaName(g_centerStagingBank, level);
   string fingerprint = CENTER_RENDER_CONTRACT_V2 + "|STYLE_SOLID|" + CenterLevelFile(level) + "|" + IntegerToString((int)CenterLevelColor(level)) + "|" +
      IntegerToString(CenterDisplayCount) + "|" + (FillCenters ? "1" : "0") + "|" + (ShowCenterLabels ? "1" : "0");
   ChanWriteSlotMeta(metaName, fingerprint, g_centerProbeRevision[level], g_centerStagedCount[level]);
   return ObjectFind(0, metaName) >= 0;
}

ENUM_CENTER_DRAW_RESULT CenterParseLevelWork(const int level)
{
   if(g_centerParseLevel == "")
      return DRAW_CENTER_FAILED;
   g_centerObjectOps = 0;
   g_centerParseStartedAt = GetTickCount();
   bool complete = false;
   while(g_centerObjectOps < 20 && (GetTickCount() - g_centerParseStartedAt < 25 || g_centerObjectOps == 0))
   {
      int objectStart = StringFind(g_centerParseInner, "{", g_centerParsePos);
      if(objectStart < 0)
      {
         complete = true;
         break;
      }
      int objectEnd = ChanFindMatchingJsonChar(g_centerParseInner, objectStart, 123, 125);
      if(objectEnd < 0)
         return DRAW_CENTER_FAILED;
      string obj = StringSubstr(g_centerParseInner, objectStart + 1, objectEnd - objectStart - 1);
      g_centerParsePos = objectEnd + 1;
      g_centerParseParsed++;
      if(g_centerParseParsed <= g_centerParseSkip)
         continue;
      datetime t1 = ChanParseDateTime(ChanGetJsonValue(obj, "start_time"));
      datetime t2 = ChanParseDateTime(ChanGetJsonValue(obj, "end_time"));
      double zd = StringToDouble(ChanGetJsonValue(obj, "zd"));
      double zg = StringToDouble(ChanGetJsonValue(obj, "zg"));
      string lifecycleState = ChanGetJsonValue(obj, "lifecycle_state");
      bool isLiveTail = lifecycleState == "LIVE_TAIL_OPEN";
      if(t1 == 0 || t2 <= t1 || zg < zd)
         continue;
      int neededOps = ShowCenterLabels ? 2 : 1;
      if(g_centerObjectOps + neededOps > 20)
         break;
      string prefix = CenterBankPrefix(g_centerParseBank, g_centerParseLevel);
      string rectName = prefix + "rect_" + IntegerToString(g_centerParseRendered);
      if(!UpsertCenterRect(rectName, t1, t2, zd, zg, CenterLevelColor(level), isLiveTail))
         return DRAW_CENTER_FAILED;
      if(ShowCenterLabels)
      {
         string labelText = g_centerParseLevel + " center";
         if(isLiveTail) labelText += " [LIVE/REPAINT]";
         else if(lifecycleState == "LEFT_INSIDE_PARENT") labelText += " [LEFT]";
         else if(lifecycleState == "PARENT_BOUNDARY_NO_LEAVE") labelText += " [PARENT END]";
         if(!UpsertCenterLabel(prefix + "label_" + IntegerToString(g_centerParseRendered), labelText,
                               t1 + (t2 - t1) / 2, zg, CenterLevelColor(level)))
            return DRAW_CENTER_FAILED;
      }
      g_centerParseRendered++;
   }
   if(!complete)
      return DRAW_CENTER_UNCHANGED;
   if(g_centerParseParsed != g_centerParseTotal)
      return DRAW_CENTER_FAILED;
   g_centerStagedCount[level] = g_centerParseRendered;
   if(!CenterWriteSlotMeta(level))
      return DRAW_CENTER_FAILED;
   PrintFormat("[SIDE_PATH_CENTER_RUNTIME] CENTER_STAGE symbol=%s stage=parse level=%d count=%d generation=%s",
               _Symbol, level, g_centerParseRendered, g_centerGeneration);
   g_centerParseJson = "";
   g_centerParseInner = "";
   g_centerParseLevel = "";
   return DRAW_CENTER_UPDATED;
}

ENUM_CENTER_DRAW_RESULT DrawCenterLevel(string level, bool enabled, string templateName, color lineColor)
{
   int levelIndex = (int)StringToInteger(StringSubstr(level, 1));
   string expectedRevision = CenterExpectedRevision(levelIndex);
   if(!enabled)
   {
      g_centerStagedCount[levelIndex] = 0;
      return DRAW_CENTER_UNCHANGED;
   }
   if(RequireGenerationConsistency && expectedRevision != "" &&
      g_centerProbeRevision[levelIndex] == expectedRevision)
      return DRAW_CENTER_UNCHANGED;
   CenterStartReadLevel(levelIndex);
   if(g_centerParseLevel == "")
      return DRAW_CENTER_FAILED;
   if(!CenterReadFileText(ChanResolveFallbackJsonFileName(ChanResolveTemplateFileName(templateName)), g_centerParseJson))
      return DRAW_CENTER_FAILED;
   return DRAW_CENTER_UPDATED;
}

void CenterBeginCycle()
{
   g_centerCycleStartedUs = g_centerStartupTiming && g_centerStartupStartedUs > 0 ?
      g_centerStartupStartedUs : GetMicrosecondCount();
   g_centerStartupTiming = false;
   g_centerCycleOwnedByInstance = true;
   g_centerFirstVisibleLogged = false;
   g_centerAllVisibleLogged = false;
   g_centerCycleKind = g_centerManifestLoaded && g_centerManifestCommit ? "update" : "cold";
   g_centerOldBank = g_centerActiveBank;
   for(int level = 0; level < 5; level++)
      g_centerOldCount[level] = g_centerCommittedCount[level];
   g_centerStagingBank = g_centerActiveBank == CENTER_BANK_A ? CENTER_BANK_B : CENTER_BANK_A;
   g_centerPendingTargetBank = g_centerStagingBank;
   g_centerPendingPhase = CENTER_PHASE_BUILD;
   g_centerCommitDurable = false;
   g_centerShowCheckpointPending = false;
   g_centerHideCheckpointPending = false;
   g_centerStageLevel = 0;
   g_centerReadLevel = 0;
   g_centerVerifyLevel = 0;
   g_centerSwapCursor = 0;
   g_centerCleanupBank = "";
   g_centerCleanupLegacy = false;
   g_centerCleanupCommit = false;
   g_centerCleanupExact = false;
   g_centerCleanupReason = "";
   for(int level = 0; level < 5; level++)
   {
      g_centerEnabled[level] = CenterLevelEnabled(level);
      g_centerStagedCount[level] = 0;
      g_centerProbeRevision[level] = "";
   }
   if(!CenterPersistPending())
   {
      CenterRollbackTransaction("pending begin");
      CenterRegisterFailure("pending begin");
      return;
   }
   g_centerState = CENTER_STATE_GENERATION;
}

void CenterRollbackTransaction(const string reason)
{
   PrintFormat("[SIDE_PATH_CENTER_RUNTIME] CENTER_FAILED symbol=%s stage=%d reason=%s",
               _Symbol, (int)g_centerState, reason);
   g_centerCleanupBank = g_centerStagingBank;
   g_centerCleanupLegacy = false;
   g_centerCleanupCommit = false;
   g_centerCleanupExact = false;
   g_centerCleanupReason = "rollback";
   g_centerRecoveryCleanup = true;
   g_centerCleanupCursor = -1;
   g_centerCleanupScanType = 0;
   g_centerCleanupScanTotal = -1;
   g_centerState = CENTER_STATE_CLEANUP;
}

void CenterPrepareCleanup(const string bank, const bool legacy, const bool commit)
{
   g_centerCleanupBank = bank;
   g_centerCleanupLegacy = legacy;
   g_centerCleanupCommit = commit;
   g_centerCleanupExact = false;
   g_centerCleanupReason = "repair";
   g_centerCleanupCursor = -1;
   g_centerCleanupScanType = 0;
   g_centerCleanupScanTotal = -1;
   g_centerCleanupLevel = 0;
   g_centerCleanupIndex = 0;
   g_centerCleanupMetaLevel = 0;
   g_centerCleanupOps = 0;
   g_centerState = CENTER_STATE_CLEANUP;
}

void CenterBeginRetainedRepair()
{
   g_centerRepairRequired = true;
   g_centerAfterReactivate = CENTER_STATE_IDLE;
   CenterClearGate();
   // A period change may interrupt old-bank cleanup.  Empty only that inactive
   // bank before reusing it, so its obsolete tail cannot become visible again.
   // The surviving committed bank is never hidden or deleted by this recovery.
   string repairBank = g_centerActiveBank == CENTER_BANK_A ? CENTER_BANK_B : CENTER_BANK_A;
   CenterPrepareCleanup(repairBank, false, false);
   g_centerRecoveryCleanup = true;
}

ENUM_OBJECT CenterCleanupObjectType(const int typeIndex)
{
   if(typeIndex == 0) return OBJ_RECTANGLE;
   if(typeIndex == 1) return OBJ_TEXT;
   return OBJ_LABEL;
}

bool CenterCleanupExactBatch()
{
   g_centerCleanupOps = 0;
   while(g_centerCleanupLevel < 5 && g_centerCleanupOps < 20)
   {
      int count = g_centerOldCount[g_centerCleanupLevel];
      if(g_centerCleanupIndex >= count)
      {
         g_centerCleanupLevel++;
         g_centerCleanupIndex = 0;
         continue;
      }
      string prefix = CenterBankPrefix(g_centerCleanupBank, "L" + IntegerToString(g_centerCleanupLevel));
      string suffix = IntegerToString(g_centerCleanupIndex++);
      string rectName = prefix + "rect_" + suffix;
      string labelName = prefix + "label_" + suffix;
      if(ObjectFind(0, rectName) >= 0)
      {
         if(!CenterSetVisibility(rectName, false) || !ObjectDelete(0, rectName))
         {
            g_centerCleanupIndex--;
            CenterRegisterFailure("exact cleanup rectangle");
            return false;
         }
      }
      g_centerCleanupOps++;
      if(g_centerCleanupOps >= 20)
         break;
      if(ObjectFind(0, labelName) >= 0)
      {
         if(!CenterSetVisibility(labelName, false) || !ObjectDelete(0, labelName))
         {
            g_centerCleanupIndex--;
            CenterRegisterFailure("exact cleanup label");
            return false;
         }
      }
      g_centerCleanupOps++;
   }
   while(g_centerCleanupLevel >= 5 && g_centerCleanupMetaLevel < 5 && g_centerCleanupOps < 20)
   {
      string metaName = CenterSlotMetaName(g_centerCleanupBank, g_centerCleanupMetaLevel++);
      string activeMetaName = CenterSlotMetaName(g_centerActiveBank, g_centerCleanupMetaLevel - 1);
      if(CenterObjectNamesMayCollide(metaName, activeMetaName))
      {
         g_centerCleanupOps++;
         continue;
      }
      if(ObjectFind(0, metaName) >= 0 && !ObjectDelete(0, metaName))
      {
         g_centerCleanupMetaLevel--;
         CenterRegisterFailure("exact cleanup meta");
         return false;
      }
      g_centerCleanupOps++;
   }
   return g_centerCleanupLevel >= 5 && g_centerCleanupMetaLevel >= 5;
}

bool CenterCleanupFilteredBatch()
{
   int attempts = 0;
   g_centerCleanupOps = 0;
   // A chart user or another indicator may delete objects between timer events.
   // Preserve the next index, but recheck the size of its type on each batch.
   g_centerCleanupScanTotal = -1;
   while(g_centerCleanupScanType < 3 && attempts < 200 && g_centerCleanupOps < 20)
   {
      ENUM_OBJECT objectType = CenterCleanupObjectType(g_centerCleanupScanType);
      if(g_centerCleanupScanTotal < 0)
      {
         g_centerCleanupScanTotal = ObjectsTotal(0, 0, objectType);
         if(g_centerCleanupScanTotal < 0)
         {
            CenterRegisterFailure("filtered cleanup count");
            return false;
         }
         if(g_centerCleanupCursor < 0 || g_centerCleanupCursor >= g_centerCleanupScanTotal)
            g_centerCleanupCursor = g_centerCleanupScanTotal - 1;
      }
      if(g_centerCleanupCursor < 0)
      {
         g_centerCleanupScanType++;
         g_centerCleanupScanTotal = -1;
         continue;
      }
      string name = ObjectName(0, g_centerCleanupCursor, 0, objectType);
      if(name == "")
      {
         int available = ObjectsTotal(0, 0, objectType);
         if(available < 0 || g_centerCleanupCursor < available)
            CenterRegisterFailure("filtered cleanup name");
         return false;
      }
      g_centerCleanupCursor--;
      attempts++;
      bool owned = g_centerCleanupLegacy ? (IsOwnedCenterLegacyObject(name) || IsOwnedCenterBankObject(name, "")) :
         IsOwnedCenterBankObject(name, g_centerCleanupBank);
      if(!owned && IsOwnedCenterMetaName(name))
         owned = g_centerCleanupLegacy || (StringLen(g_centerCleanupBank) > 0 &&
            IsOwnedCenterMetaForBank(name, g_centerCleanupBank));
      if(owned && ObjectFind(0, name) >= 0)
      {
         if(!CenterSetVisibility(name, false) || !ObjectDelete(0, name))
         {
            g_centerCleanupCursor++;
            CenterRegisterFailure("filtered cleanup object");
            return false;
         }
         g_centerCleanupOps++;
      }
      if(g_centerCleanupCursor < 0)
      {
         g_centerCleanupScanType++;
         g_centerCleanupScanTotal = -1;
      }
   }
   return g_centerCleanupScanType >= 3;
}

bool CenterCleanupBatch()
{
   bool complete = g_centerCleanupExact ? CenterCleanupExactBatch() : CenterCleanupFilteredBatch();
   if(!complete)
      return false;
   g_centerCleanupCursor = -1;
   g_centerCleanupScanType = 0;
   g_centerCleanupScanTotal = -1;
   ulong timingStart = g_centerCycleStartedUs > 0 ? g_centerCycleStartedUs :
      (g_centerStartupTiming ? g_centerStartupStartedUs : 0);
   if(timingStart > 0)
   {
      long elapsedMs = (long)((GetMicrosecondCount() - timingStart) / 1000);
      PrintFormat("[SIDE_PATH_CENTER_RUNTIME] CENTER_CLEANUP_DONE symbol=%s kind=%s reason=%s elapsed_ms=%I64d exact=%d",
                  _Symbol, g_centerCycleKind, g_centerCleanupReason, elapsedMs,
                  g_centerCleanupExact ? 1 : 0);
   }
   if(g_centerRecoveryCleanup)
   {
      g_centerRecoveryCleanup = false;
      CenterClearPending();
       g_centerValidateCacheOnStartup = g_centerManifestLoaded && g_centerManifestCommit &&
          !g_centerRepairRequired;
      g_centerState = CENTER_STATE_STARTUP;
      return true;
   }
    if(g_centerCleanupCommit)
    {
       CenterClearPending();
       CenterPersistOwner();
        CenterClearFailureBackoff();
        g_centerRepairRequired = false;
        g_centerManifestBackupValid = false;
       PrintFormat("[SIDE_PATH_CENTER_RUNTIME] CENTER_COMPLETE symbol=%s generation=%s bank=%s counts=%d,%d,%d,%d,%d",
                   _Symbol, g_centerGeneration, g_centerActiveBank, g_centerStagedCount[0],
                   g_centerStagedCount[1], g_centerStagedCount[2], g_centerStagedCount[3], g_centerStagedCount[4]);
       g_centerState = CENTER_STATE_IDLE;
        g_centerCycleStartedUs = 0;
        g_centerCycleKind = "";
    }
    else
       g_centerState = CENTER_STATE_STARTUP;
   return true;
}

bool CenterSwapHideWork()
{
   int ops = 0;
   while(g_centerStageLevel < 5 && ops < 20)
   {
      int count = g_centerOldCount[g_centerStageLevel];
      string level = "L" + IntegerToString(g_centerStageLevel);
      string prefix = CenterBankPrefix(g_centerOldBank, level);
      if(g_centerSwapCursor < count)
      {
         int needed = ShowCenterLabels ? 2 : 1;
         if(ops + needed > 20)
            break;
         string rectName = prefix + "rect_" + IntegerToString(g_centerSwapCursor);
         if(!CenterHideIfPresent(rectName) ||
            (ShowCenterLabels && !CenterHideIfPresent(prefix + "label_" + IntegerToString(g_centerSwapCursor))))
         {
            CenterRegisterFailure("hide visibility");
            return false;
         }
         g_centerSwapCursor++;
         ops += needed;
         continue;
      }
      g_centerStageLevel++;
      g_centerSwapCursor = 0;
   }
   if(g_centerStageLevel >= 5)
   {
      g_centerHideCheckpointPending = true;
      if(!CenterPersistPending())
      {
         CenterRegisterFailure("pending hide complete");
         g_centerState = CENTER_STATE_HIDE_OLD;
         return false;
      }
      g_centerHideCheckpointPending = false;
      g_centerStageLevel = 0;
      g_centerSwapCursor = 0;
      g_centerPendingPhase = CENTER_PHASE_CLEANUP;
      if(!CenterPersistPending())
      {
         CenterRegisterFailure("pending cleanup");
         g_centerStageLevel = 5;
         g_centerPendingPhase = CENTER_PHASE_HIDE;
         g_centerHideCheckpointPending = true;
         g_centerState = CENTER_STATE_HIDE_OLD;
         return false;
      }
      g_centerCleanupBank = g_centerOldBank;
      g_centerCleanupLegacy = false;
      g_centerCleanupCommit = true;
      g_centerCleanupExact = g_centerCycleOwnedByInstance &&
         CenterBankValid(g_centerOldBank) && CenterBankValid(g_centerActiveBank) &&
         g_centerOldBank != g_centerActiveBank;
      g_centerCleanupReason = "commit";
      g_centerCleanupLevel = 0;
      g_centerCleanupIndex = 0;
      g_centerCleanupMetaLevel = 0;
      g_centerState = CENTER_STATE_CLEANUP;
   }
   else if(!CenterPersistPending())
   {
      CenterRegisterFailure("pending hide cursor");
      return false;
   }
   return true;
}

void CenterResetCacheCheck(const bool forUnchanged)
{
   g_centerCacheCheckLevel = 0;
   g_centerCacheCheckIndex = 0;
   g_centerCacheCheckOps = 0;
   g_centerCacheCheckFailed = false;
   g_centerCacheCheckForUnchanged = forUnchanged;
}

// Returns 0 while work remains, 1 when the durable manifest window is complete,
// -1 for a missing/wrong-type object, and -2 for a retryable visibility failure.
int CenterCacheCheckWork()
{
   if(!g_centerManifestLoaded || !g_centerManifestCommit)
      return -1;
   g_centerCacheCheckOps = 0;
   while(g_centerCacheCheckLevel < 5 && g_centerCacheCheckOps < 20)
   {
      int level = g_centerCacheCheckLevel;
      int count = g_centerEnabled[level] ? g_centerCommittedCount[level] : 0;
      if(g_centerCacheCheckIndex >= count)
      {
         g_centerCacheCheckLevel++;
         g_centerCacheCheckIndex = 0;
         continue;
      }
      int objectOps = ShowCenterLabels ? 2 : 1;
      if(g_centerCacheCheckOps + objectOps > 20)
         break;
      string prefix = CenterBankPrefix(g_centerActiveBank, "L" + IntegerToString(level));
      int index = g_centerCacheCheckIndex++;
      g_centerCacheCheckOps++;
      string rectName = prefix + "rect_" + IntegerToString(index);
       int reactivateResult = (int)CenterReactivateObject(rectName, OBJ_RECTANGLE);
       if(reactivateResult == CENTER_REACTIVATE_VISIBILITY)
       {
          g_centerCacheCheckIndex--;
          return CENTER_REACTIVATE_VISIBILITY;
       }
       if(reactivateResult == CENTER_REACTIVATE_STRUCTURE)
      {
         g_centerCacheCheckFailed = true;
         return -1;
      }
      if(ShowCenterLabels)
      {
         string labelName = prefix + "label_" + IntegerToString(index);
         g_centerCacheCheckOps++;
          reactivateResult = (int)CenterReactivateObject(labelName, OBJ_TEXT);
          if(reactivateResult == CENTER_REACTIVATE_VISIBILITY)
          {
             g_centerCacheCheckIndex--;
             return CENTER_REACTIVATE_VISIBILITY;
          }
          if(reactivateResult == CENTER_REACTIVATE_STRUCTURE)
         {
            g_centerCacheCheckFailed = true;
            return -1;
         }
      }
   }
   if(g_centerCacheCheckLevel < 5)
      return 0;
   return g_centerCacheCheckFailed ? -1 : 1;
}

void CenterCaptureCleanupManifest()
{
   g_centerMismatchBank = g_centerActiveBank;
   for(int level = 0; level < 5; level++)
      g_centerMismatchCount[level] = g_centerCommittedCount[level];
   g_centerMismatchLevel = 0;
   g_centerMismatchCursor = 0;
   g_centerMismatchScanCursor = -1;
   g_centerMismatchScanType = 0;
   g_centerMismatchScanTotal = -1;
}

void CenterQueueOwnedCleanup(const bool hideCommittedFirst)
{
   CenterCaptureCleanupManifest();
   CenterClearGate();
   CenterClearManifest();
   CenterClearOwner();
   g_centerValidateCacheOnStartup = false;
   g_centerCleanupBank = "";
   g_centerCleanupLegacy = true;
   g_centerCleanupCommit = false;
   g_centerCleanupExact = false;
   g_centerCleanupReason = "startup_preclean";
   g_centerRecoveryCleanup = true;
   g_centerCleanupCursor = -1;
   g_centerCleanupScanType = 0;
   if(hideCommittedFirst && StringLen(g_centerMismatchBank) > 0)
   {
      g_centerState = CENTER_STATE_HIDE_MISMATCH;
      return;
   }
   g_centerState = CENTER_STATE_CLEANUP;
}

void CenterRollbackAfterShowFailure(const string reason)
{
   string failedBank = g_centerActiveBank;
   bool restoredBackup = false;
   if(g_centerManifestBackupValid)
   {
      // A previous committed bank remains the source of truth until the
      // replacement bank is fully hidden/removed.
      if(!CenterRestoreManifestBackup())
      {
         CenterClearManifest();
         CenterClearGate();
         CenterClearOwner();
      }
      else
         restoredBackup = true;
      g_centerManifestBackupValid = false;
   }
   if(!restoredBackup)
   {
      // First-build (or otherwise uncommitted) failure: invalidate every
      // durable field for the failed target, restore the old bank/counts in
      // memory, then let the bounded cleanup remove only that target.
      CenterClearManifest();
      CenterClearGate();
      CenterClearOwner();
      if(StringLen(g_centerOldBank) > 0)
         g_centerActiveBank = g_centerOldBank;
      else
         g_centerActiveBank = failedBank == CENTER_BANK_A ? CENTER_BANK_B : CENTER_BANK_A;
      g_centerStagingBank = failedBank;
      for(int level = 0; level < 5; level++)
      {
         g_centerCommittedCount[level] = g_centerOldCount[level];
         g_centerStagedCount[level] = 0;
         g_centerCommittedRevision[level] = 0;
      }
      g_centerLastCompletedAt = 0;
   }
   g_centerPendingPhase = CENTER_PHASE_BUILD;
   g_centerCommitDurable = false;
   g_centerCleanupBank = failedBank;
   g_centerCleanupLegacy = false;
   g_centerCleanupCommit = false;
   g_centerCleanupExact = false;
   g_centerCleanupReason = "show_rollback";
   g_centerRecoveryCleanup = true;
   g_centerCleanupCursor = -1;
   g_centerCleanupScanType = 0;
   g_centerState = CENTER_STATE_CLEANUP;
   CenterRegisterFailure(reason);
}

bool CenterHideMismatchWork()
{
   int ops = 0;
   while(g_centerMismatchLevel < 5 && ops < 20)
   {
      int count = g_centerMismatchCount[g_centerMismatchLevel];
      string level = "L" + IntegerToString(g_centerMismatchLevel);
      if(g_centerMismatchCursor < count)
      {
         if(ops + 2 > 20)
            break;
         string prefix = CenterBankPrefix(g_centerMismatchBank, level);
         string rectName = prefix + "rect_" + IntegerToString(g_centerMismatchCursor);
         string labelName = prefix + "label_" + IntegerToString(g_centerMismatchCursor);
         if(!CenterHideIfPresent(rectName) || !CenterHideIfPresent(labelName))
         {
            CenterRegisterFailure("mismatch hide visibility");
            return false;
         }
         g_centerMismatchCursor++;
         ops += 2;
         continue;
      }
      g_centerMismatchLevel++;
      g_centerMismatchCursor = 0;
   }
   // A symbol change makes the old prefix unknowable from the current inputs.
   // The marker is unique to this indicator, so scan only center-owned names and
   // hide at most 20 per heartbeat before the delete batch runs.
   int attempts = 0;
   g_centerMismatchScanTotal = -1;
   while(g_centerMismatchLevel >= 5 && g_centerMismatchScanType < 3 && attempts < 200 && ops < 20)
   {
      ENUM_OBJECT objectType = CenterCleanupObjectType(g_centerMismatchScanType);
      if(g_centerMismatchScanTotal < 0)
      {
         g_centerMismatchScanTotal = ObjectsTotal(0, 0, objectType);
         if(g_centerMismatchScanTotal < 0)
         {
            CenterRegisterFailure("mismatch scan count");
            return false;
         }
         if(g_centerMismatchScanCursor < 0 || g_centerMismatchScanCursor >= g_centerMismatchScanTotal)
            g_centerMismatchScanCursor = g_centerMismatchScanTotal - 1;
      }
      if(g_centerMismatchScanCursor < 0)
      {
         g_centerMismatchScanType++;
         g_centerMismatchScanTotal = -1;
         continue;
      }
      string name = ObjectName(0, g_centerMismatchScanCursor, 0, objectType);
      if(name == "")
      {
         int available = ObjectsTotal(0, 0, objectType);
         if(available < 0 || g_centerMismatchScanCursor < available)
            CenterRegisterFailure("mismatch scan name");
         return false;
      }
      g_centerMismatchScanCursor--;
      attempts++;
      if(IsOwnedCenterBankObject(name, ""))
      {
         if(!CenterHideIfPresent(name))
         {
            g_centerMismatchScanCursor++;
            CenterRegisterFailure("mismatch scan visibility");
            return false;
         }
         ops++;
      }
      if(g_centerMismatchScanCursor < 0)
      {
         g_centerMismatchScanType++;
         g_centerMismatchScanTotal = -1;
      }
   }
   if(g_centerMismatchScanType < 3)
      return false;
   g_centerCleanupCursor = -1;
   g_centerCleanupScanType = 0;
   g_centerState = CENTER_STATE_CLEANUP;
   return true;
}

bool CenterSwapShowWork()
{
   int ops = 0;
   bool firstBecameVisible = false;
   while(g_centerStageLevel < 5 && ops < 20)
   {
      int count = g_centerStagedCount[g_centerStageLevel];
      string level = "L" + IntegerToString(g_centerStageLevel);
      string prefix = CenterBankPrefix(g_centerActiveBank, level);
      if(g_centerSwapCursor < count)
      {
         int needed = ShowCenterLabels ? 2 : 1;
         if(ops + needed > 20)
            break;
         string rectName = prefix + "rect_" + IntegerToString(g_centerSwapCursor);
         if(!CenterSetVisibility(rectName, true) ||
            (ShowCenterLabels && !CenterSetVisibility(prefix + "label_" + IntegerToString(g_centerSwapCursor), true)))
         {
            CenterRollbackAfterShowFailure("show visibility");
            return false;
         }
         if(!g_centerFirstVisibleLogged)
            firstBecameVisible = true;
         g_centerSwapCursor++;
         ops += needed;
         continue;
      }
      g_centerStageLevel++;
      g_centerSwapCursor = 0;
   }
   bool allVisible = g_centerStageLevel >= 5;
   if(firstBecameVisible)
   {
      ChartRedraw();
      long elapsedMs = g_centerCycleStartedUs > 0 ?
         (long)((GetMicrosecondCount() - g_centerCycleStartedUs) / 1000) : -1;
      PrintFormat("[SIDE_PATH_CENTER_RUNTIME] CENTER_SHOW_FIRST symbol=%s kind=%s elapsed_ms=%I64d bank=%s",
                  _Symbol, g_centerCycleKind, elapsedMs, g_centerActiveBank);
      g_centerFirstVisibleLogged = true;
   }
   if(allVisible && !g_centerAllVisibleLogged)
   {
      if(!firstBecameVisible && g_centerFirstVisibleLogged)
         ChartRedraw();
      long elapsedMs = g_centerCycleStartedUs > 0 ?
         (long)((GetMicrosecondCount() - g_centerCycleStartedUs) / 1000) : -1;
      PrintFormat("[SIDE_PATH_CENTER_RUNTIME] CENTER_SHOW_ALL symbol=%s kind=%s elapsed_ms=%I64d bank=%s counts=%d,%d,%d,%d,%d",
                  _Symbol, g_centerCycleKind, elapsedMs, g_centerActiveBank,
                  g_centerStagedCount[0], g_centerStagedCount[1], g_centerStagedCount[2],
                  g_centerStagedCount[3], g_centerStagedCount[4]);
      g_centerAllVisibleLogged = true;
   }
   if(allVisible)
   {
      g_centerShowCheckpointPending = true;
      g_centerPendingPhase = CENTER_PHASE_HIDE;
      if(!CenterPersistPending())
      {
         CenterRegisterFailure("pending show complete");
         g_centerStageLevel = 5;
         g_centerPendingPhase = CENTER_PHASE_SHOW;
         return false;
      }
      g_centerShowCheckpointPending = false;
      g_centerStageLevel = 0;
      g_centerSwapCursor = 0;
      g_centerHideCheckpointPending = false;
      g_centerState = CENTER_STATE_HIDE_OLD;
   }
   else if(!CenterPersistPending())
   {
      CenterRegisterFailure("pending show cursor");
      return false;
   }
   return true;
}

bool CenterCommitWork()
{
   if(!g_centerCommitDurable)
   {
      if(!CommitCenterManifest())
      {
         CenterRollbackTransaction("manifest commit");
         CenterRegisterFailure("manifest commit");
         return false;
      }
      g_centerCommitDurable = true;
   }
   // Keep the old committed bank visible until both manifest and gate are durable.
   g_centerLastCompletedAt = CenterClockNow();
   if(!CenterPersistGate())
   {
      if(g_centerManifestBackupValid)
      {
         if(!CenterRestoreManifestBackup())
         {
            CenterClearManifest();
            CenterClearGate();
            CenterClearOwner();
         }
      }
      else
      {
         CenterClearManifest();
         CenterClearGate();
         CenterClearOwner();
      }
      g_centerManifestBackupValid = false;
      g_centerCommitDurable = false;
      g_centerPendingPhase = CENTER_PHASE_BUILD;
      g_centerCleanupBank = g_centerPendingTargetBank;
      g_centerCleanupLegacy = false;
      g_centerCleanupCommit = false;
      g_centerCleanupExact = false;
      g_centerCleanupReason = "gate_rollback";
      g_centerRecoveryCleanup = true;
      g_centerCleanupCursor = -1;
      g_centerCleanupScanType = 0;
      g_centerState = CENTER_STATE_CLEANUP;
      CenterRegisterFailure("gate commit");
      return false;
   }
   if(g_centerActiveBank != g_centerPendingTargetBank)
   {
      g_centerOldBank = g_centerActiveBank;
      g_centerActiveBank = g_centerPendingTargetBank;
      g_centerStagingBank = g_centerOldBank;
   }
   g_centerStageLevel = 0;
   g_centerSwapCursor = 0;
   g_centerPendingPhase = CENTER_PHASE_SHOW;
   if(!CenterPersistPending())
   {
      CenterRegisterFailure("pending show");
      return false;
   }
   g_centerShowCheckpointPending = false;
   g_centerState = CENTER_STATE_SHOW_NEW;
   return true;
}

bool CenterWorkUnit()
{
   if(g_centerState == CENTER_STATE_STARTUP || g_centerState == CENTER_STATE_IDLE)
   {
      if(g_centerState == CENTER_STATE_STARTUP && g_centerValidateCacheOnStartup)
      {
         // A show failure with a valid backup restores the old committed bank;
         // validate that bank in bounded timer work before deciding whether a
         // rebuild is needed.  This avoids a 1-second spin or a dead STARTUP
         // when RefreshSeconds=0.
         g_centerValidateCacheOnStartup = false;
         CenterResetCacheCheck(false);
         g_centerState = CENTER_STATE_CACHE_CHECK;
         return true;
      }
      if(!CenterDue())
      {
         if(g_centerState == CENTER_STATE_STARTUP && !g_centerPending)
         {
            g_centerState = CENTER_STATE_IDLE;
            g_centerStartupTiming = false;
         }
         return true;
      }
      CenterBeginCycle();
      return true;
   }
   if(g_centerState == CENTER_STATE_REACTIVATE)
   {
      int reactivateResult = CenterReactivateWork();
      if(reactivateResult == 0)
         return true;
      if(reactivateResult == CENTER_REACTIVATE_STRUCTURE)
      {
         PrintFormat("[SIDE_PATH_CENTER_RUNTIME] CENTER_REACTIVATE_INVALID symbol=%s bank=%s",
                     _Symbol, g_centerActiveBank);
          // Repair through the inactive bank.  Keep every surviving committed
          // object visible until the complete replacement has been shown.
          CenterBeginRetainedRepair();
         return true;
      }
      if(reactivateResult == CENTER_REACTIVATE_VISIBILITY)
      {
         CenterRegisterFailure("reactivate visibility");
         return false;
      }
      CenterClearFailureBackoff();
      PrintFormat("[SIDE_PATH_CENTER_RUNTIME] CENTER_REACTIVATED symbol=%s bank=%s counts=%d,%d,%d,%d,%d",
                  _Symbol, g_centerActiveBank, g_centerCommittedCount[0],
                  g_centerCommittedCount[1], g_centerCommittedCount[2],
                  g_centerCommittedCount[3], g_centerCommittedCount[4]);
       g_centerState = g_centerAfterReactivate;
       return true;
    }
    if(g_centerState == CENTER_STATE_GENERATION)
   {
      if(!CenterReadGenerationMarker())
      {
         CenterRollbackTransaction("generation marker");
         CenterRegisterFailure("generation marker");
         return false;
      }
        if(!g_centerRepairRequired && CenterManifestMatchesCandidate())
       {
          CenterResetCacheCheck(true);
          g_centerState = CENTER_STATE_CACHE_CHECK;
          return true;
       }
      g_centerStageLevel = 0;
      g_centerState = CENTER_STATE_PROBE;
      return true;
   }
   if(g_centerState == CENTER_STATE_CACHE_CHECK)
   {
       int cacheResult = CenterCacheCheckWork();
       if(cacheResult == 0)
          return true;
       if(cacheResult == CENTER_REACTIVATE_VISIBILITY)
       {
          CenterRegisterFailure("cache visibility");
          return false;
       }
      if(cacheResult < 0)
      {
          PrintFormat("[SIDE_PATH_CENTER_RUNTIME] CENTER_CACHE_REPAIR symbol=%s bank=%s retained=1 cleanup=0",
                      _Symbol, g_centerActiveBank);
          CenterBeginRetainedRepair();
          return true;
      }
      if(g_centerCacheCheckForUnchanged)
      {
         g_lastValidatedGenerationRevision = g_centerGeneration;
         g_centerLastCompletedAt = CenterClockNow();
         if(!CenterPersistGate())
         {
            CenterRegisterFailure("unchanged gate");
            return false;
         }
         CenterClearPending();
         CenterClearFailureBackoff();
         PrintFormat("[SIDE_PATH_CENTER_RUNTIME] CENTER_UNCHANGED symbol=%s generation=%s bank=%s",
                     _Symbol, g_centerGeneration, g_centerActiveBank);
         g_centerState = CENTER_STATE_IDLE;
         g_centerCycleStartedUs = 0;
         g_centerCycleKind = "";
         return true;
      }
      g_centerState = CENTER_STATE_IDLE;
      return true;
   }
   if(g_centerState == CENTER_STATE_PROBE)
   {
      if(g_centerStageLevel >= 5)
      {
         g_centerReadLevel = 0;
         g_centerState = CENTER_STATE_READ;
         return true;
      }
      if(!CenterProbeOneLevel(g_centerStageLevel))
      {
         CenterRollbackTransaction("center probe");
         CenterRegisterFailure("center probe");
         return false;
      }
      g_centerStageLevel++;
      return true;
   }
   if(g_centerState == CENTER_STATE_READ)
   {
      if(g_centerReadLevel >= 5)
      {
         g_centerState = CENTER_STATE_VERIFY;
         return true;
      }
      int level = g_centerReadLevel;
      if(!g_centerEnabled[level])
      {
         g_centerStagedCount[level] = 0;
         g_centerReadLevel++;
         return true;
      }
      CenterStartReadLevel(level);
      if(g_centerParseLevel == "")
      {
         CenterRollbackTransaction("center read");
         CenterRegisterFailure("center read");
         return false;
      }
      g_centerState = CENTER_STATE_PARSE;
      return true;
   }
   if(g_centerState == CENTER_STATE_PARSE)
   {
      int level = (int)StringToInteger(StringSubstr(g_centerParseLevel, 1));
      ENUM_CENTER_DRAW_RESULT result = CenterParseLevelWork(level);
      if(result == DRAW_CENTER_FAILED)
      {
         CenterRollbackTransaction("center parse");
         CenterRegisterFailure("center parse");
         return false;
      }
      if(g_centerParseLevel == "")
      {
         g_centerReadLevel++;
         g_centerState = CENTER_STATE_READ;
      }
      return true;
   }
   if(g_centerState == CENTER_STATE_VERIFY)
   {
      if(g_centerVerifyLevel < 5)
      {
         if(!CenterProbeOneLevel(g_centerVerifyLevel))
         {
            CenterRollbackTransaction("final center probe");
            CenterRegisterFailure("final center probe");
            return false;
         }
         g_centerVerifyLevel++;
         return true;
      }
      if(!CenterGenerationStillMatches())
      {
         CenterRollbackTransaction("generation changed");
         CenterRegisterFailure("generation changed");
         return false;
      }
      g_lastValidatedGenerationRevision = g_centerGeneration;
      g_centerSwapCursor = 0;
      g_centerPendingPhase = CENTER_PHASE_COMMIT;
      if(!CenterPersistPending())
      {
         CenterRollbackTransaction("pending commit");
         CenterRegisterFailure("pending commit");
         return false;
      }
      g_centerState = CENTER_STATE_COMMIT;
      return true;
   }
   if(g_centerState == CENTER_STATE_COMMIT)
      return CenterCommitWork();
   if(g_centerState == CENTER_STATE_SHOW_NEW)
      return CenterSwapShowWork();
   if(g_centerState == CENTER_STATE_HIDE_OLD)
      return CenterSwapHideWork();
   if(g_centerState == CENTER_STATE_CLEANUP)
      return CenterCleanupBatch();
   if(g_centerState == CENTER_STATE_HIDE_MISMATCH)
      return CenterHideMismatchWork();
   if(g_centerState == CENTER_STATE_ROLLBACK)
   {
      CenterRollbackTransaction("rollback");
      return true;
   }
   return true;
}

int OnInit()
{
   g_centerStartupStartedUs = GetMicrosecondCount();
   g_centerStartupTiming = true;
   g_centerCycleOwnedByInstance = false;
   IndicatorSetString(INDICATOR_SHORTNAME, "Chan Sidepath Centers L0-L4");
   g_centerOwnerKey = CenterChartKey("CSC_O_");
   g_centerGateKey = CenterChartKey("CSC_G_");
   g_centerManifestKey = CenterChartKey("CSC_M_");
   g_centerPendingKey = CenterChartKey("CSC_P_");
   g_centerOwnerValue = BuildCenterOwnerValue();
   g_formingCountL0 = FormingDiscoverCount(0);
   g_formingCountL1 = FormingDiscoverCount(1);
   g_formingCountL2 = FormingDiscoverCount(2);
   g_formingRevision = "";
   g_formingGeneration = "";
   g_formingNextCheck = 0;
   g_formingJson = "";
   g_centerState = CENTER_STATE_STARTUP;
   g_centerCleanupCursor = -1;
   g_centerCleanupScanType = 0;
   g_centerCleanupExact = false;
    g_centerRecoveryCleanup = false;
    g_centerCleanupCommit = false;
    g_centerAfterReactivate = CENTER_STATE_IDLE;
   CenterLoadOwner();
   CenterLoadGate();
   bool manifestValid = LoadCenterManifest();
   bool pendingValid = CenterLoadPending();
   if(pendingValid)
   {
      g_centerCycleStartedUs = GetMicrosecondCount();
      g_centerCycleKind = "recovery";
   }
    bool ownerMatches = CenterOwnerMatches();
    bool canReuse = CenterCanReuseAcrossChartPeriods();
    int visibilityResult = 0;
    if(ownerMatches && manifestValid && canReuse)
    {
       visibilityResult = CenterRestoreCommittedVisibility();
       if(visibilityResult == CENTER_REACTIVATE_STRUCTURE)
          g_centerRepairRequired = true;
    }
   if(pendingValid && ownerMatches && manifestValid && canReuse &&
      g_centerPendingPhase >= CENTER_PHASE_COMMIT &&
      (g_centerPendingPhase <= CENTER_PHASE_CLEANUP))
   {
      // A committed manifest survives a crash.  Continue its show/hide phase
      // while the old bank remains available for rollback until the swap ends.
      g_centerOldBank = g_centerActiveBank == CENTER_BANK_A ? CENTER_BANK_B : CENTER_BANK_A;
      g_centerStagingBank = g_centerOldBank;
      g_centerCommitDurable = g_centerActiveBank == g_centerPendingTargetBank;
      if(g_centerPendingPhase == CENTER_PHASE_COMMIT)
         g_centerState = CENTER_STATE_COMMIT;
      else if(g_centerPendingPhase == CENTER_PHASE_SHOW)
         g_centerState = CENTER_STATE_SHOW_NEW;
      else if(g_centerPendingPhase == CENTER_PHASE_HIDE)
         g_centerState = CENTER_STATE_HIDE_OLD;
      else
      {
         g_centerCleanupBank = g_centerOldBank;
         g_centerCleanupLegacy = false;
         g_centerCleanupCommit = true;
         g_centerCleanupExact = false;
         g_centerCleanupReason = "recovery";
         g_centerCleanupLevel = 0;
         g_centerCleanupIndex = 0;
         g_centerCleanupMetaLevel = 0;
         g_centerCleanupCursor = -1;
         g_centerState = CENTER_STATE_CLEANUP;
      }
   }
   else if(pendingValid && ownerMatches && manifestValid && canReuse)
   {
      // BUILD is not committed: discard only the immutable pending target and
      // leave the previously committed bank visible.
      g_centerCleanupBank = g_centerPendingTargetBank;
      g_centerCleanupLegacy = false;
      g_centerCleanupCommit = false;
      g_centerCleanupExact = false;
      g_centerCleanupReason = "recovery";
      g_centerRecoveryCleanup = true;
      g_centerCleanupCursor = -1;
      g_centerCleanupScanType = 0;
      g_centerState = CENTER_STATE_CLEANUP;
   }
   else if(!ownerMatches || !manifestValid || !canReuse)
   {
      // OnInit only records the cleanup intent.  The first timer heartbeat
      // hides the known committed bank in bounded batches before deleting it.
      CenterQueueOwnedCleanup(manifestValid);
   }
   else
   {
       // The complete committed window is already visible in OnInit.  A healthy
       // period change needs no timer redraw or JSON read; retry API failures in
       // bounded work, or build a replacement while preserving surviving objects.
       g_centerReactivateLevel = 0;
       g_centerReactivateIndex = 0;
       if(visibilityResult == CENTER_REACTIVATE_OK)
          g_centerState = CENTER_STATE_IDLE;
       else
          g_centerState = CENTER_STATE_REACTIVATE;
    }
    if(pendingValid && ownerMatches && manifestValid && canReuse &&
       g_centerPendingPhase >= CENTER_PHASE_COMMIT && visibilityResult != CENTER_REACTIVATE_OK)
    {
       // Never hide/delete the previous bank while the committed replacement
       // cannot be shown.  Retry visibility before resuming that phase; a real
       // structural loss takes the retained-bank repair path in REACTIVATE.
       g_centerAfterReactivate = g_centerState;
       g_centerReactivateLevel = 0;
       g_centerReactivateIndex = 0;
       g_centerState = CENTER_STATE_REACTIVATE;
    }
    if(g_centerState == CENTER_STATE_IDLE)
       g_centerStartupTiming = false;
    PrintFormat("[SIDE_PATH_CENTER_RUNTIME] INIT_CACHE symbol=%s chart=%I64d owner=%d manifest=%d reuse=%d pending=%d phase=%d bank=%s visibility=%d retained=%d cleanup=%d counts=%d,%d,%d,%d,%d",
                _Symbol, ChartID(), ownerMatches ? 1 : 0, manifestValid ? 1 : 0,
                canReuse ? 1 : 0, pendingValid ? 1 : 0, g_centerPendingPhase,
                g_centerActiveBank, visibilityResult,
                (ownerMatches && manifestValid && canReuse) ? 1 : 0,
                (!ownerMatches || !manifestValid || !canReuse) ? 1 : 0,
                g_centerCommittedCount[0], g_centerCommittedCount[1],
                g_centerCommittedCount[2], g_centerCommittedCount[3], g_centerCommittedCount[4]);
   PrintFormat("[SIDE_PATH_CENTER_RUNTIME] INIT symbol=%s", _Symbol);
   if(!CenterArmWorkTimer())
   {
      return INIT_FAILED;
   }
   return INIT_SUCCEEDED;
}

int OnCalculate(const int rates_total, const int prev_calculated, const datetime &time[],
                const double &open[], const double &high[], const double &low[], const double &close[],
                const long &tick_volume[], const long &volume[], const int &spread[])
{
   bool retryWaiting = g_centerNextRetryAt > 0 && CenterClockNow() < g_centerNextRetryAt;
   if(!retryWaiting && (g_centerState != CENTER_STATE_IDLE || CenterDue()))
      CenterArmWorkTimer();
   return rates_total;
}

void OnTimer()
{
   if(IsStopped())
      return;
   if(g_centerState == CENTER_STATE_HIDE_MISMATCH || g_centerState == CENTER_STATE_CLEANUP ||
      g_centerState == CENTER_STATE_ROLLBACK)
   {
      CenterWorkUnit();
      if(g_centerState == CENTER_STATE_IDLE)
         FormingRefresh();
      CenterScheduleNextWake();
      return;
   }
   if(g_centerNextRetryAt > 0 && CenterClockNow() < g_centerNextRetryAt)
   {
      FormingRefresh();
      CenterScheduleNextWake();
      return;
   }
   CenterWorkUnit();
   if(g_centerState == CENTER_STATE_IDLE)
      FormingRefresh();
   CenterScheduleNextWake();
}

void OnDeinit(const int reason)
{
   CenterStopTimer();
   if(FormingClear())
      ChartRedraw();
    if((reason == REASON_CHARTCHANGE || reason == REASON_RECOMPILE) && !g_centerPending)
   {
      PrintFormat("[SIDE_PATH_CENTER_RUNTIME] DEINIT symbol=%s reason=%d preserved=1", _Symbol, reason);
      return;
   }
    if(reason == REASON_CHARTCHANGE || reason == REASON_RECOMPILE)
   {
      // Keep pending credentials across a chart period change so the next
      // instance can resume or clean the exact transaction target.
      PrintFormat("[SIDE_PATH_CENTER_RUNTIME] DEINIT symbol=%s reason=%d preserved=1 pending=%d",
                  _Symbol, reason, g_centerPending ? 1 : 0);
      return;
   }
   if(DeleteObjectsOnRemove)
   {
      // Precise manifest ranges are bounded by CenterDisplayCount (20 by
      // default).  CenterDisplayCount=0 intentionally means full history and
      // may require a longer synchronous unload cleanup.
      DeleteCenterLevelObjects("L0");
      DeleteCenterLevelObjects("L1");
      DeleteCenterLevelObjects("L2");
      DeleteCenterLevelObjects("L3");
      DeleteCenterLevelObjects("L4");
      CenterDeleteSlotMeta(CENTER_BANK_A);
      CenterDeleteSlotMeta(CENTER_BANK_B);
      CenterClearPending();
      CenterClearGate();
      CenterClearManifest();
      CenterClearOwner();
   }
   PrintFormat("[SIDE_PATH_CENTER_RUNTIME] DEINIT symbol=%s reason=%d", _Symbol, reason);
}
