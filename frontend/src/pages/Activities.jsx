import { useSync } from '../contexts/SyncContext';
import ErrorBanner from '../components/ErrorBanner';
import SubmissionsChart from '../components/SubmissionsChart';
import ActiveStudentsChart from '../components/ActiveStudentsChart';
import { formatMonthLabel } from '../utils/monthWindow.js';

export default function Activities() {
  const { data, error, refresh } = useSync();
  const submissions = data.submissions;
  const financials = data.financials;
  const community = financials?.community || {};
  const commentsMonthly = community.comments_monthly || {};

  const commentsChartData = {
    months: Object.entries(commentsMonthly)
      .map(([key, val]) => {
        const [y, m] = key.split('-');
        return {
          month: formatMonthLabel(Number(m), Number(y)),
          year: Number(y),
          monthNum: Number(m),
          total: val,
          correct: val,
        };
      })
      .sort((a, b) => a.year * 100 + a.monthNum - (b.year * 100 + b.monthNum)),
  };

  return (
    <div className="flex flex-col flex-1 gap-4 min-h-0">
      {error && <ErrorBanner message={error} onRetry={refresh} />}

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 flex-1 min-h-0">
        <ActiveStudentsChart
          data={data.activeStudents}
          hatched
          lightLabel="Уникальные студенты"
          darkLabel="Повторные записи"
          darkTooltipOverlap
          tooltipRight
        />
        <ActiveStudentsChart
          data={data.certificates}
          title="Сертификаты"
          primaryColor="#DB62C4"
          secondaryColor="#B70094"
          hatched
          lightLabel="Обычные"
          darkLabel="С отличием"
          darkTooltipOverlap
        />
        <SubmissionsChart
          data={commentsChartData}
          title="Комментарии"
          correctLabel="Комментарии"
          primaryColor="#b8860b"
          secondaryColor="#6b4f0a"
          hideTotalLegend
          tooltipRight
        />
        <SubmissionsChart data={submissions || {}} />
      </div>
    </div>
  );
}
